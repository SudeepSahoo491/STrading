"""Idempotency keys end to end (PDF §57): replay, reuse, failures and a real race."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from fastapi import APIRouter, Depends, FastAPI, Request
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.main import create_api_app
from strading.core.config import Settings
from strading.core.envelope import StrictModel
from strading.core.errors import AppError, ErrorCode
from strading.db.engine import Database
from strading.ops.idempotency import (
    REPLAYED_HEADER,
    IdempotencyGuard,
    IdempotentOutcome,
    fingerprint_request,
    idempotency,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PROBE_DDL = (
    "CREATE TABLE public.idem_probe (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), "
    "label text NOT NULL)",
    "GRANT SELECT, INSERT ON public.idem_probe TO strading_app",
)


class ProbeIn(StrictModel):
    label: str = Field(max_length=40)


async def _principal(request: Request) -> str:
    # Stand-in for the authenticated principal (P3).
    return request.headers.get("X-Test-Principal", "USR-ALICE")


def _app(db: Database) -> FastAPI:
    app = create_api_app(Settings(env="test", database_url=None, redis_url=None))
    router = APIRouter(prefix="/__test__")

    @router.post("/probe", status_code=201)
    async def create_probe(
        body: ProbeIn,
        guard: IdempotencyGuard = Depends(idempotency("probe.create", _principal)),  # noqa: B008
    ) -> Any:
        async def operation(session: AsyncSession) -> IdempotentOutcome:
            row = (
                await session.execute(
                    text("INSERT INTO public.idem_probe (label) VALUES (:l) RETURNING id"),
                    {"l": body.label},
                )
            ).one()
            await asyncio.sleep(0.05)  # widen the race window
            return IdempotentOutcome(201, {"id": str(row.id), "label": body.label})

        return await guard.run(operation)

    @router.post("/fails")
    async def always_fails(
        guard: IdempotencyGuard = Depends(idempotency("probe.fail", _principal)),  # noqa: B008
    ) -> Any:
        async def operation(session: AsyncSession) -> IdempotentOutcome:
            await session.execute(text("INSERT INTO public.idem_probe (label) VALUES ('x')"))
            raise AppError(ErrorCode.CONFLICT_STATE, "Not now.")

        return await guard.run(operation)

    app.include_router(router)
    app.state.db = db
    return app


@pytest.fixture
async def client(db_urls: DbUrls) -> AsyncIterator[httpx2.AsyncClient]:
    await execute(db_urls.migrator, PROBE_DDL[0])
    await execute(db_urls.migrator, PROBE_DDL[1])
    async with database(db_urls.app, pool_size=20) as db:
        transport = httpx2.ASGITransport(app=_app(db))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _count(db_urls: DbUrls) -> int:
    return int((await execute(db_urls.migrator, "SELECT count(*) FROM public.idem_probe"))[0][0])


def _headers(key: str, principal: str = "USR-ALICE") -> dict[str, str]:
    return {"Idempotency-Key": key, "X-Test-Principal": principal}


async def test_replay_returns_the_identical_response(
    client: httpx2.AsyncClient, db_urls: DbUrls
) -> None:
    key = str(uuid.uuid4())
    first = await client.post("/__test__/probe", json={"label": "a"}, headers=_headers(key))
    second = await client.post("/__test__/probe", json={"label": "a"}, headers=_headers(key))

    assert first.status_code == second.status_code == 201
    assert second.content == first.content  # byte-for-byte the stored envelope
    assert REPLAYED_HEADER.lower() not in first.headers
    assert second.headers[REPLAYED_HEADER] == "true"
    assert await _count(db_urls) == 1


async def test_same_key_with_a_different_body_is_rejected(
    client: httpx2.AsyncClient, db_urls: DbUrls
) -> None:
    key = str(uuid.uuid4())
    await client.post("/__test__/probe", json={"label": "a"}, headers=_headers(key))
    reused = await client.post("/__test__/probe", json={"label": "b"}, headers=_headers(key))

    assert reused.status_code == 422
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert await _count(db_urls) == 1


async def test_key_order_in_json_does_not_change_the_fingerprint() -> None:
    assert fingerprint_request("POST", "e", b'{"a":1,"b":2}') == fingerprint_request(
        "POST", "e", b'{ "b": 2, "a": 1 }'
    )


async def test_keys_are_scoped_per_principal(client: httpx2.AsyncClient, db_urls: DbUrls) -> None:
    key = str(uuid.uuid4())
    await client.post("/__test__/probe", json={"label": "a"}, headers=_headers(key, "USR-ALICE"))
    other = await client.post(
        "/__test__/probe", json={"label": "a"}, headers=_headers(key, "USR-BOB")
    )

    assert other.status_code == 201
    assert REPLAYED_HEADER.lower() not in other.headers
    assert await _count(db_urls) == 2


@pytest.mark.parametrize(("value", "issue"), [(None, "missing"), ("not-a-uuid", "uuid_parsing")])
async def test_missing_or_malformed_key_is_a_validation_error(
    client: httpx2.AsyncClient, db_urls: DbUrls, value: str | None, issue: str
) -> None:
    headers = {} if value is None else {"Idempotency-Key": value}
    response = await client.post("/__test__/probe", json={"label": "a"}, headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["details"] == [{"loc": "header.Idempotency-Key", "type": issue}]
    assert await _count(db_urls) == 0


async def test_a_failed_request_does_not_consume_its_key(
    client: httpx2.AsyncClient, db_urls: DbUrls
) -> None:
    key = str(uuid.uuid4())
    for _ in range(2):
        response = await client.post("/__test__/fails", headers=_headers(key))
        assert response.status_code == 409
        assert REPLAYED_HEADER.lower() not in response.headers
    assert await _count(db_urls) == 0
    stored = await execute(db_urls.migrator, "SELECT count(*) FROM ops.idempotency_keys")
    assert stored[0][0] == 0


async def test_concurrent_duplicates_create_exactly_one_record(
    client: httpx2.AsyncClient, db_urls: DbUrls
) -> None:
    key = str(uuid.uuid4())
    responses = await asyncio.gather(
        *(
            client.post("/__test__/probe", json={"label": "race"}, headers=_headers(key))
            for _ in range(10)
        )
    )

    assert {r.status_code for r in responses} == {201}
    assert len({r.text for r in responses}) == 1  # every caller sees the same response
    assert sum(1 for r in responses if r.headers.get(REPLAYED_HEADER) == "true") == 9
    assert await _count(db_urls) == 1


async def test_duplicate_that_waits_too_long_gets_conflict(db_urls: DbUrls) -> None:
    key = uuid.uuid4()
    fingerprint = fingerprint_request("POST", "probe.slow", b"{}")
    async with database(db_urls.app, pool_size=4) as db:

        def guard(timeout_ms: int) -> IdempotencyGuard:
            return IdempotencyGuard(
                db,
                principal_id="USR-ALICE",
                endpoint="probe.slow",
                key=key,
                fingerprint=fingerprint,
                retention=timedelta(hours=24),
                lock_timeout_ms=timeout_ms,
            )

        started = asyncio.Event()

        async def slow(_: AsyncSession) -> IdempotentOutcome:
            started.set()
            await asyncio.sleep(1.5)
            return IdempotentOutcome(200, {"done": True})

        async def fast(_: AsyncSession) -> IdempotentOutcome:
            return IdempotentOutcome(200, {"done": "second"})

        first = asyncio.create_task(guard(10_000).run(slow))
        await started.wait()
        with pytest.raises(AppError) as caught:
            await guard(200).run(fast)
        assert caught.value.code is ErrorCode.CONFLICT_STATE
        assert (await first).status_code == 200
