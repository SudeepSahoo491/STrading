"""The per-user read limit on authenticated consumer GET routes (owner, Q-061).

``api.read.user``: 120 requests per 60-second fixed window per authenticated user, on the
shared limiter. The key is the caller's identity, never the requested resource ID, so changing
the ID in the URL never resets the count; the limit is checked after authentication and before
any object lookup, so a ``429`` never depends on whether an object exists.
"""

from __future__ import annotations

import secrets
import time
from types import SimpleNamespace

import pytest

from strading.auth import rate_limit
from strading.auth.dependencies import READ_BUCKET
from strading.auth.rate_limit import RateLimiter
from strading.auth.tokens import generate_signing_key_pem
from strading.core.ids import CROCKFORD_ALPHABET
from tests.integration.auth_helpers import Account, api_client, build_app
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database
from tests.integration.order_helpers import (
    OrdersApi,
    P6Env,
    create_order,
    listing_for_sale,
    p6_env,
    phone,
    publish_p6_policies,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

LIMIT = 120
WINDOW = 60


def _random(prefix: str) -> str:
    return f"{prefix}-" + "".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(12))


def _freeze(monkeypatch: pytest.MonkeyPatch, start: float | None = None) -> list[float]:
    """Pin the limiter's clock (only the limiter's) 30 s into a real window, so a test never
    straddles a window boundary. Returns a mutable cell to move the clock."""
    now = [start if start is not None else (int(time.time()) // WINDOW) * WINDOW + 30.0]
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: now[0]))
    return now


class Spy:
    """Wraps the app's limiter and records every (bucket, identity) it is asked to count."""

    def __init__(self, inner: RateLimiter) -> None:
        self.inner = inner
        self.calls: list[tuple[str, str]] = []

    async def hit(self, bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
        self.calls.append((bucket, identity))
        await self.inner.hit(bucket, identity, limit=limit, window_seconds=window_seconds)

    async def close(self) -> None:
        await self.inner.close()


def _spy(env: P6Env) -> Spy:
    services = env.app.state.auth_services
    spy = Spy(services.rate_limiter)
    services.rate_limiter = spy
    return spy


def _paths(order_id: str) -> list[str]:
    """Object reads by ID across the audited endpoints; mostly IDs that do not exist."""
    return [
        "/v1/orders/ORD-AAAAAAAAAAAA",
        "/v1/orders/ORD-BBBBBBBBBBBB",
        "/v1/orders/ORD-CCCCCCCCCCCC",
        f"/v1/orders/{order_id}",  # another user's real order
        f"/v1/orders/{_random('ORD')}/verification-status",
        f"/v1/transaction-verification/{_random('ORD')}",
        f"/v1/listings/{_random('LST')}",
        f"/v1/licenses/{_random('LIC')}",
        f"/v1/owned-items/{_random('LIC')}",
        f"/v1/support/tickets/{_random('TKT')}",
        "/v1/orders",
        "/v1/orders/ORD-AAAAAAAAAAAA",  # the same missing ID again
    ]


async def _setup(env: P6Env) -> tuple[Account, Account, Account, str]:
    seller = await env.member("rlseller")
    buyer = await env.member("rlbuyer")
    attacker = await env.member("rlattacker")
    listing = await listing_for_sale(env, seller)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    return seller, buyer, attacker, order_id


async def test_one_user_bucket_whatever_the_ids_and_existence_never_leaks(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p6_env(db_urls) as env:
        _seller, buyer, attacker, order_id = await _setup(env)
        _freeze(monkeypatch)
        # Below the limit: one's own order is readable; another user's order and a missing
        # order are the same generic 404.
        own = await env.api.get(f"/v1/orders/{order_id}", buyer)
        assert own.status_code == 200
        foreign = await env.api.get(f"/v1/orders/{order_id}", attacker)
        missing = await env.api.get(f"/v1/orders/{_random('ORD')}", attacker)
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json()["error"] == missing.json()["error"]
        # Different IDs, the same ID again and other endpoints all count against one bucket.
        paths = _paths(order_id)
        accepted = 2
        while accepted < LIMIT:
            response = await env.api.get(paths[accepted % len(paths)], attacker)
            assert response.status_code in (200, 404), response.text
            accepted += 1
        # Request 121: 429, whatever is asked for, and identical for a real order and a
        # missing one.
        over = [
            await env.api.get(path, attacker)
            for path in (
                f"/v1/orders/{order_id}",
                f"/v1/orders/{_random('ORD')}",
                "/v1/orders/ORD-DDDDDDDDDDDD",
                "/v1/orders",
            )
        ]
        assert {r.status_code for r in over} == {429}
        errors = [r.json()["error"] for r in over]
        assert all(e == errors[0] for e in errors)
        assert errors[0]["code"] == "RATE_LIMITED"
        assert 1 <= errors[0]["retry_after_seconds"] <= WINDOW
        assert {r.headers["Retry-After"] for r in over} == {str(errors[0]["retry_after_seconds"])}
        # Nothing about the limiter, the bucket or the identity is exposed.
        for response in over:
            assert READ_BUCKET not in response.text
            assert attacker.public_id not in response.text
            assert "rl:" not in response.text
        # Another user has an independent bucket.
        assert (await env.api.get(f"/v1/orders/{order_id}", buyer)).status_code == 200


async def test_exactly_120_reads_per_window_then_a_fresh_window(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p6_env(db_urls) as env:
        user = await env.member("rlwindow")
        clock = _freeze(monkeypatch)
        codes = [
            (await env.api.get(f"/v1/orders/{_random('ORD')}", user)).status_code
            for _ in range(LIMIT)
        ]
        assert codes == [404] * LIMIT
        assert (await env.api.get("/v1/me", user)).status_code == 429
        clock[0] += WINDOW  # the next fixed window
        assert (await env.api.get("/v1/me", user)).status_code == 200


async def test_the_key_is_the_user_never_the_requested_resource(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p6_env(db_urls) as env:
        _seller, buyer, attacker, order_id = await _setup(env)
        _freeze(monkeypatch)
        spy = _spy(env)
        ids = ["ORD-AAAAAAAAAAAA", "ORD-BBBBBBBBBBBB", "ORD-CCCCCCCCCCCC", order_id]
        for value in ids:
            await env.api.get(f"/v1/orders/{value}", attacker)
            await env.api.get(f"/v1/transaction-verification/{value}", attacker)
        await env.api.get(f"/v1/orders/{order_id}", buyer)
        reads = [call for call in spy.calls if call[0] == READ_BUCKET]
        assert reads == [(READ_BUCKET, attacker.public_id)] * 8 + [(READ_BUCKET, buyer.public_id)]
        assert all(
            value not in bucket + identity for value in ids for bucket, identity in spy.calls
        )
        # Writes keep their own buckets and never count as reads (no double counting).
        spy.calls.clear()
        listing = await listing_for_sale(env, await env.member("rlseller2"))
        await create_order(env, attacker, listing)
        buckets = [bucket for bucket, identity in spy.calls if identity == attacker.public_id]
        assert "orders.create.user" in buckets
        assert READ_BUCKET not in buckets


async def test_verification_polling_stays_well_below_the_limit(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p6_env(db_urls) as env:
        _seller, buyer, _attacker, order_id = await _setup(env)
        clock = _freeze(monkeypatch)
        # The app re-fetches the status about every 5 s (12 a minute) plus the order view.
        for _ in range(36):  # three minutes
            assert (
                await env.api.get(f"/v1/orders/{order_id}/verification-status", buyer)
            ).status_code == 200
            assert (await env.api.get(f"/v1/orders/{order_id}", buyer)).status_code == 200
            clock[0] += 5


async def test_reads_share_one_redis_bucket_across_api_instances(
    db_urls: DbUrls, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    await publish_p6_policies(db_urls)
    pem = generate_signing_key_pem()  # both instances accept the same access tokens
    async with database(db_urls.app, pool_size=10) as db:
        first = build_app(db, redis_url=redis_url, access_token_signing_key=pem)
        second = build_app(db, redis_url=redis_url, access_token_signing_key=pem)
        async with api_client(first) as auth_a, api_client(second) as auth_b:
            api_a, api_b = OrdersApi(auth_a), OrdersApi(auth_b)
            user = await api_a.member(phone(901), "rlredis")
            other = await api_a.member(phone(902), "rlredis2")
            limiter = first.state.auth_services.rate_limiter
            for stale in await limiter._client.keys(f"rl:{READ_BUCKET}:*"):
                await limiter._client.delete(stale)  # reads made while signing up
            _freeze(monkeypatch)
            for n in range(LIMIT):
                api = api_a if n % 2 == 0 else api_b
                assert (await api.get(f"/v1/orders/{_random('ORD')}", user)).status_code == 404
            for api in (api_a, api_b):  # the count is shared: both instances refuse
                limited = await api.get(f"/v1/orders/{_random('ORD')}", user)
                assert limited.status_code == 429
                assert limited.headers["Retry-After"]
            assert (await api_b.get("/v1/orders", other)).status_code == 200
            try:
                raw = await limiter._client.keys(f"rl:{READ_BUCKET}:*")
                keys = [k.decode() if isinstance(k, bytes) else str(k) for k in raw]
                assert len(keys) == 2  # one per user, never per order ID
                assert all(user.public_id not in key and "ORD-" not in key for key in keys)
            finally:
                await limiter._client.flushdb()


async def test_reads_fail_closed_when_redis_is_unreachable(db_urls: DbUrls) -> None:
    await publish_p6_policies(db_urls)
    pem = generate_signing_key_pem()
    async with database(db_urls.app, pool_size=5) as db:
        healthy = build_app(db, access_token_signing_key=pem)
        broken = build_app(
            db,
            access_token_signing_key=pem,
            redis_url="redis://127.0.0.1:1/0",
            readiness_timeout_seconds=0.5,
        )
        async with api_client(healthy) as auth_ok, api_client(broken) as auth_down:
            user = await OrdersApi(auth_ok).member(phone(903), "rlclosed")
            response = await OrdersApi(auth_down).get(f"/v1/orders/{_random('ORD')}", user)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert "redis" not in response.text.lower()
