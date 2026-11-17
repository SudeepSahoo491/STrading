"""The in-memory limiter (local and test runs) keeps every bucket's own window: a bucket with a
short window never resets the count of a bucket with a longer one (found 2026-11-15 when a
daily per-phone limit was silently reset by an hourly per-IP limit in the same request)."""

from __future__ import annotations

import pytest

from strading.auth.rate_limit import MemoryRateLimiter
from strading.core.errors import AppError, ErrorCode

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_an_hourly_bucket_never_resets_a_daily_one() -> None:
    limiter = MemoryRateLimiter()
    for _ in range(3):
        await limiter.hit("ip.hourly", "1.2.3.4", limit=100, window_seconds=3600)
        await limiter.hit("phone.daily", "p", limit=3, window_seconds=86400)
    await limiter.hit("ip.hourly", "1.2.3.4", limit=100, window_seconds=3600)
    with pytest.raises(AppError) as refused:
        await limiter.hit("phone.daily", "p", limit=3, window_seconds=86400)
    assert refused.value.code == ErrorCode.RATE_LIMITED


async def test_buckets_and_identities_are_counted_separately() -> None:
    limiter = MemoryRateLimiter()
    await limiter.hit("a", "x", limit=1, window_seconds=60)
    await limiter.hit("a", "y", limit=1, window_seconds=60)
    await limiter.hit("b", "x", limit=1, window_seconds=60)
    with pytest.raises(AppError):
        await limiter.hit("a", "x", limit=1, window_seconds=60)
