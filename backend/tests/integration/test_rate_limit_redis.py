"""The Redis rate limiter against real Redis 7, and its fail-closed outage policy (D-045)."""

from __future__ import annotations

import pytest

from strading.auth.rate_limit import RedisRateLimiter
from strading.core.errors import AppError, ErrorCode

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_limits_are_counted_in_redis_without_raw_identities(redis_url: str) -> None:
    limiter = RedisRateLimiter(redis_url)
    try:
        for _ in range(3):
            await limiter.hit("auth.start.phone", "+919876543210", limit=3, window_seconds=60)
        with pytest.raises(AppError) as caught:
            await limiter.hit("auth.start.phone", "+919876543210", limit=3, window_seconds=60)
        assert caught.value.code is ErrorCode.RATE_LIMITED
        assert caught.value.retry_after_seconds is not None

        raw_keys = await limiter._client.keys("rl:*")
        keys = [k.decode() if isinstance(k, bytes) else str(k) for k in raw_keys]
        assert keys
        assert all("9876543210" not in key for key in keys)
        ttls = [await limiter._client.ttl(key) for key in keys]
        assert all(0 < ttl <= 61 for ttl in ttls)
    finally:
        await limiter._client.flushdb()
        await limiter.close()


async def test_an_unreachable_redis_fails_closed(docker_engine: None) -> None:
    limiter = RedisRateLimiter("redis://127.0.0.1:1/0", timeout_seconds=0.5)
    try:
        with pytest.raises(AppError) as caught:
            await limiter.hit("auth.start.ip", "203.0.113.0/24", limit=100, window_seconds=60)
    finally:
        await limiter.close()
    assert caught.value.code is ErrorCode.SERVICE_UNAVAILABLE
