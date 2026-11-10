"""Wake-ups after commits and the next timer deadline, on real PostgreSQL (D-127, F6)."""

from __future__ import annotations

import secrets

import pytest

from strading.jobs.schedule import next_wake_at, uploads_waiting
from strading.ops.outbox import enqueue_event
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import create_order, listing_for_sale, p6_env, scalar

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


class Notes:
    def __init__(self) -> None:
        self.calls: list[frozenset[str]] = []

    async def notify(self, event_types: frozenset[str]) -> None:
        self.calls.append(event_types)


async def test_only_a_committed_event_wakes_a_worker(db_urls: DbUrls) -> None:
    async with database(db_urls.app) as db:
        notes = Notes()
        db.notifier = notes
        async with db.transaction() as session:
            await enqueue_event(
                session, aggregate_type="test", aggregate_id="1", event_type="t.one", payload={}
            )
            await enqueue_event(
                session, aggregate_type="test", aggregate_id="2", event_type="t.two", payload={}
            )
        assert notes.calls == [frozenset({"t.one", "t.two"})]

        async def rolled_back() -> None:
            async with db.transaction() as session:
                await enqueue_event(
                    session,
                    aggregate_type="test",
                    aggregate_id="3",
                    event_type="t.lost",
                    payload={},
                )
                raise RuntimeError("rolled back")

        with pytest.raises(RuntimeError):
            await rolled_back()
        async with db.transaction() as session:
            pass  # a transaction without events wakes nobody
        assert notes.calls == [frozenset({"t.one", "t.two"})]


async def test_the_next_wake_is_the_buyer_lock_deadline(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        assert await next_wake_at(env.db) is None  # nothing timed yet
        seller = await env.member(f"sel{secrets.token_hex(3)}")
        buyer = await env.member(f"buy{secrets.token_hex(3)}")
        listing = await listing_for_sale(env, seller)
        due = await next_wake_at(env.db)
        assert due is not None  # the listing's end (D-122)
        order_id = (await create_order(env, buyer, listing))["order_id"]
        lock = await scalar(
            env, "SELECT lock_expires_at FROM core.orders WHERE public_id = :p", {"p": order_id}
        )
        assert await next_wake_at(env.db) == lock
        assert lock < due  # 29 minutes, well before the listing ends


async def test_the_sweep_wakes_the_media_processor_only_for_a_waiting_upload(
    db_urls: DbUrls,
) -> None:
    async with database(db_urls.admin) as jobs_db, database(db_urls.app) as app_db:
        assert await uploads_waiting(jobs_db) is False
        async with app_db.transaction() as session:
            event_id = await enqueue_event(
                session,
                aggregate_type="upload",
                aggregate_id="u-1",
                event_type="upload.received",
                payload={},
            )
        # Just published: the push is still on its way, the sweep leaves it alone.
        assert await uploads_waiting(jobs_db) is False
        await execute(
            db_urls.migrator,
            "UPDATE ops.outbox_events SET created_at = now() - interval '5 minutes' WHERE id = :i",
            {"i": event_id},
        )
        assert await uploads_waiting(jobs_db) is True
        await execute(
            db_urls.migrator,
            "INSERT INTO ops.event_consumptions (consumer, event_id, status, attempts) "
            "VALUES ('media-processor', :i, 'DONE', 1)",
            {"i": event_id},
        )
        assert await uploads_waiting(jobs_db) is False
