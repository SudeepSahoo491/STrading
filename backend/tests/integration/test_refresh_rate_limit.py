"""B6: the per-IP limit on the public ``/v1/auth/refresh`` (D-046, D-091).

``auth.refresh.ip``: a fixed window per client address on the shared limiter, generous by
default (300 per 60 s) because of carrier-grade NAT. It runs before the integrity check and
before any token lookup, so a limited request never rotates, revokes or reads a token, and
requests under the limit behave exactly as before (rotation, reuse detection, revocation).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from strading.auth import rate_limit
from strading.auth.dependencies import REFRESH_IP_BUCKET
from strading.auth.tokens import generate_signing_key_pem
from strading.db.engine import Database
from tests.integration.auth_helpers import INTEGRITY, AuthApi, bearer, build_app
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE = "+919876543210"
BOB = "+919812345678"
LIMIT = 3
WINDOW = 60
IP_A = "198.51.100.7"
IP_B = "203.0.113.9"


def _freeze(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Pin the limiter's clock (only the limiter's) 30 s into a real window, so a test never
    straddles a window boundary. Returns a mutable cell to move the clock."""
    now = [(int(time.time()) // WINDOW) * WINDOW + 30.0]
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: now[0]))
    return now


@asynccontextmanager
async def _client(app: FastAPI, ip: str) -> AsyncIterator[AuthApi]:
    """An API client whose requests come from ``ip``."""
    transport = httpx2.ASGITransport(app=app, client=(ip, 40_000))
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
        yield AuthApi(client, app.state.auth_services)


def _limited_app(db: Database, **settings: Any) -> FastAPI:
    return build_app(
        db,
        auth_refresh_limit_per_ip=LIMIT,
        auth_refresh_window_seconds=WINDOW,
        **settings,
    )


async def test_below_at_and_over_the_threshold(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database(db_urls.app, pool_size=10) as db:
        app = _limited_app(db)
        async with _client(app, IP_A) as api:
            alice = await api.sign_up(ALICE, "alice")
            _freeze(monkeypatch)
            # Below and at the threshold: every rotation works and chains as before.
            token = alice.refresh_token
            for _ in range(LIMIT):
                rotated = await api.refresh(token)
                assert rotated.status_code == 200, rotated.text
                token = rotated.json()["data"]["refresh_token"]

            # Over the threshold: the standard 429 envelope with the retry time only.
            over = await api.refresh(token)
            assert over.status_code == 429
            body = over.json()
            assert body["success"] is False
            assert body["request_id"]
            error = body["error"]
            assert error["code"] == "RATE_LIMITED"
            assert 1 <= error["retry_after_seconds"] <= WINDOW
            assert over.headers["Retry-After"] == str(error["retry_after_seconds"])
            for leak in (REFRESH_IP_BUCKET, IP_A, "rl:", "redis", token):
                assert leak not in over.text


async def test_a_limited_request_never_touches_the_token_or_session(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database(db_urls.app, pool_size=10) as db:
        app = _limited_app(db)
        async with _client(app, IP_A) as api:
            alice = await api.sign_up(ALICE, "alice")
            clock = _freeze(monkeypatch)
            for _ in range(LIMIT):
                await api.refresh("rt_" + "x" * 43)  # unknown tokens count too
            assert (await api.refresh(alice.refresh_token)).status_code == 429
            # Even a forged integrity token is refused by the limit first, before anything
            # is read or revoked.
            forged = await api.client.post(
                "/v1/auth/refresh",
                json={"refresh_token": alice.refresh_token},
                headers={"X-Integrity-Token": "forged"},
            )
            assert forged.status_code == 429

            # Nothing was rotated or revoked, and the access token still works.
            sessions = await execute(
                db_urls.migrator, "SELECT revoked_at IS NULL FROM core.user_sessions"
            )
            assert sessions == [(True,)]
            me = await api.client.get("/v1/me", headers=bearer(alice.access_token))
            assert me.status_code == 200

            # A fresh window: the same refresh token rotates normally.
            clock[0] += WINDOW
            rotated = await api.refresh(alice.refresh_token)
            assert rotated.status_code == 200, rotated.text


async def test_the_window_resets(db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch) -> None:
    async with database(db_urls.app, pool_size=10) as db:
        app = _limited_app(db)
        async with _client(app, IP_A) as api:
            clock = _freeze(monkeypatch)
            codes = [(await api.refresh("rt_" + "y" * 43)).status_code for _ in range(LIMIT + 1)]
            assert codes == [401] * LIMIT + [429]
            clock[0] += WINDOW
            assert (await api.refresh("rt_" + "y" * 43)).status_code == 401


async def test_each_address_has_its_own_bucket(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database(db_urls.app, pool_size=10) as db:
        app = _limited_app(db)
        async with _client(app, IP_A) as api_a, _client(app, IP_B) as api_b:
            bob = await api_b.sign_up(BOB, "bob")
            _freeze(monkeypatch)
            for _ in range(LIMIT):
                await api_a.refresh("rt_" + "z" * 43)
            assert (await api_a.refresh("rt_" + "z" * 43)).status_code == 429
            # Another address is unaffected.
            assert (await api_b.refresh(bob.refresh_token)).status_code == 200


async def test_sessions_rotation_and_reuse_detection_are_unchanged(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with database(db_urls.app, pool_size=10) as db:
        app = _limited_app(db)
        async with _client(app, IP_A) as api:
            alice = await api.sign_up(ALICE, "alice")
            _freeze(monkeypatch)
            newer = (await api.refresh(alice.refresh_token)).json()["data"]
            replay = await api.refresh(alice.refresh_token)  # under the limit: reuse
            assert replay.status_code == 401
            assert replay.json()["error"]["code"] == "SESSION_REVOKED"
            me = await api.client.get("/v1/me", headers=bearer(newer["access_token"]))
            assert me.json()["error"]["code"] == "SESSION_REVOKED"
            # The other sign-in endpoints keep their own buckets.
            start = await api.client.post("/v1/auth/start", json={"phone": BOB}, headers=INTEGRITY)
            assert start.status_code == 200


async def test_one_redis_bucket_across_api_instances(
    db_urls: DbUrls, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pem = generate_signing_key_pem()
    async with database(db_urls.app, pool_size=10) as db:
        first = _limited_app(db, redis_url=redis_url, access_token_signing_key=pem)
        second = _limited_app(db, redis_url=redis_url, access_token_signing_key=pem)
        limiter = first.state.auth_services.rate_limiter
        try:
            async with _client(first, IP_A) as api_1, _client(second, IP_A) as api_2:
                _freeze(monkeypatch)
                for n in range(LIMIT):
                    api = api_1 if n % 2 == 0 else api_2
                    assert (await api.refresh("rt_" + "w" * 43)).status_code == 401
                for api in (api_1, api_2):  # the count is shared: both instances refuse
                    limited = await api.refresh("rt_" + "w" * 43)
                    assert limited.status_code == 429
                    assert limited.headers["Retry-After"]
                raw = await limiter._client.keys(f"rl:{REFRESH_IP_BUCKET}:*")
                keys = [k.decode() if isinstance(k, bytes) else str(k) for k in raw]
                assert len(keys) == 1
                assert all(IP_A not in key for key in keys)  # addresses are hashed
        finally:
            await limiter._client.flushdb()


async def test_refresh_fails_closed_when_redis_is_unreachable(db_urls: DbUrls) -> None:
    async with database(db_urls.app, pool_size=5) as db:
        broken = _limited_app(db, redis_url="redis://127.0.0.1:1/0", readiness_timeout_seconds=0.5)
        async with _client(broken, IP_A) as api:
            response = await api.refresh("rt_" + "v" * 43)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert "redis" not in response.text.lower()
