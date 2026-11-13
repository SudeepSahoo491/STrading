"""Transactional outbox: commit coupling, at-least-once dispatch, retries, parallel workers."""

from __future__ import annotations

import asyncio

import pytest

from strading.core.request_context import correlation_scope
from strading.ops.outbox import (
    DispatchResult,
    OutboxMessage,
    dispatch_pending,
    enqueue_event,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


class RecordingPublisher:
    def __init__(self, *, fail: bool = False, delay: float = 0.0) -> None:
        self.published: list[OutboxMessage] = []
        self._fail = fail
        self._delay = delay

    async def publish(self, message: OutboxMessage) -> None:
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._fail:
            raise RuntimeError("broker down: token=abc")  # text must never be stored
        self.published.append(message)


async def _enqueue(url: str, n: int, *, event_type: str = "probe.created") -> None:
    async with database(url) as db, db.transaction() as session:
        for i in range(n):
            await enqueue_event(
                session,
                aggregate_type="probe",
                aggregate_id=f"PRB-{i}",
                event_type=event_type,
                payload={"index": i},
            )


async def test_event_exists_only_if_the_business_transaction_commits(db_urls: DbUrls) -> None:
    async def business_transaction_that_fails() -> None:
        async with database(db_urls.app) as db, db.transaction() as session:
            await enqueue_event(
                session,
                aggregate_type="probe",
                aggregate_id="PRB-1",
                event_type="probe.created",
                payload={},
            )
            raise RuntimeError("business rule failed")

    with pytest.raises(RuntimeError, match="business rule failed"):
        await business_transaction_that_fails()
    assert (await execute(db_urls.migrator, "SELECT count(*) FROM ops.outbox_events"))[0][0] == 0


async def test_committed_events_are_published_once(db_urls: DbUrls) -> None:
    await _enqueue(db_urls.app, 3)
    publisher = RecordingPublisher()
    async with database(db_urls.app) as db:
        first = await dispatch_pending(db, publisher)
        second = await dispatch_pending(db, publisher)

    assert first == DispatchResult(published=3, failed=0)
    assert second == DispatchResult(published=0, failed=0)
    assert [m.aggregate_id for m in publisher.published] == ["PRB-0", "PRB-1", "PRB-2"]


async def test_correlation_id_travels_with_the_event(db_urls: DbUrls) -> None:
    with correlation_scope("REQ-01M3C820MQJ70B6D9BB1H4181R"):
        await _enqueue(db_urls.app, 1)
    publisher = RecordingPublisher()
    async with database(db_urls.app) as db:
        await dispatch_pending(db, publisher)
    assert publisher.published[0].correlation_id == "REQ-01M3C820MQJ70B6D9BB1H4181R"


async def test_failures_are_retried_and_record_only_the_error_type(db_urls: DbUrls) -> None:
    await _enqueue(db_urls.app, 1)
    async with database(db_urls.app) as db:
        for _ in range(3):
            assert await dispatch_pending(
                db, RecordingPublisher(fail=True), max_attempts=3
            ) == DispatchResult(published=0, failed=1)
        # Exhausted events are no longer picked up.
        assert await dispatch_pending(db, RecordingPublisher(), max_attempts=3) == DispatchResult(
            published=0, failed=0
        )
    row = (
        await execute(
            db_urls.migrator, "SELECT attempts, last_error, dispatched_at FROM ops.outbox_events"
        )
    )[0]
    assert row == (3, "RuntimeError", None)


async def test_parallel_dispatchers_never_publish_an_event_twice(db_urls: DbUrls) -> None:
    await _enqueue(db_urls.app, 40)
    publishers = [RecordingPublisher(delay=0.005) for _ in range(4)]
    async with database(db_urls.app, pool_size=8) as db:
        await asyncio.gather(*(dispatch_pending(db, p, batch_size=15) for p in publishers))
        await asyncio.gather(*(dispatch_pending(db, p, batch_size=15) for p in publishers))

    ids = [m.id for p in publishers for m in p.published]
    assert len(ids) == 40
    assert len(set(ids)) == 40
    remaining = await execute(
        db_urls.migrator, "SELECT count(*) FROM ops.outbox_events WHERE dispatched_at IS NULL"
    )
    assert remaining[0][0] == 0
