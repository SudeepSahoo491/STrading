"""Application rate limits for authentication (PDF §49, D-028).

Fixed-window counters per bucket and identity (phone lookup hash, IP, user). Identities are
hashed before they become keys, so Redis never holds phone numbers or IP addresses.

**Redis outage policy (D-038 follow-up, D-045): fail closed.** Authentication endpoints are
low-volume and abuse-sensitive (OTP abuse, credential stuffing), so when Redis cannot answer,
they return ``503 SERVICE_UNAVAILABLE`` instead of running without limits. Readiness already
fails while Redis is unreachable.

``MemoryRateLimiter`` exists for local and test runs without Redis.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import math
import time
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

from strading.core.errors import AppError, ErrorCode
from strading.core.redis_client import redis_client

logger = logging.getLogger(__name__)


class RateLimiter(Protocol):
    async def hit(self, bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
        """Count one attempt; raise ``RATE_LIMITED`` (with ``retry_after``) over the limit."""
        ...

    async def close(self) -> None: ...


def _key(bucket: str, identity: str, window_seconds: int, now: float) -> tuple[str, int]:
    window = int(now // window_seconds)
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
    retry_after = max(1, math.ceil((window + 1) * window_seconds - now))
    return f"rl:{bucket}:{digest}:{window}", retry_after


def _limited(retry_after: int) -> AppError:
    return AppError(ErrorCode.RATE_LIMITED, retry_after_seconds=retry_after)


class RedisRateLimiter:
    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 2.0,
        iam_auth: bool = False,
        ca_pem: str | None = None,
    ) -> None:
        self._client: Redis = redis_client(
            url, timeout_seconds=timeout_seconds, iam_auth=iam_auth, ca_pem=ca_pem
        )

    async def hit(self, bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
        key, retry_after = _key(bucket, identity, window_seconds, time.time())
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_seconds + 1, nx=True)
                count, _ = await pipe.execute()
        except RedisError as exc:
            logger.error(  # noqa: TRY400 - the error type is enough; no traceback noise
                "rate_limiter_unavailable", extra={"error_type": type(exc).__name__}
            )
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from exc
        if int(count) > limit:
            raise _limited(retry_after)

    async def close(self) -> None:
        result = self._client.aclose()
        if inspect.isawaitable(result):
            await result


class MemoryRateLimiter:
    """In-process counters for local and test runs only (not shared between processes)."""

    def __init__(self) -> None:
        # key -> (count, end of the key's own window). Each key expires with its own window, so
        # buckets with different window lengths (hourly, daily) never reset each other.
        self._counts: dict[str, tuple[int, float]] = {}
        self._lock = asyncio.Lock()

    async def hit(self, bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
        now = time.time()
        key, retry_after = _key(bucket, identity, window_seconds, now)
        window_end = (int(now // window_seconds) + 1) * window_seconds
        async with self._lock:
            self._counts = {k: v for k, v in self._counts.items() if v[1] > now}
            count = self._counts.get(key, (0, window_end))[0] + 1
            self._counts[key] = (count, window_end)
        if count > limit:
            raise _limited(retry_after)

    async def close(self) -> None:
        return None
