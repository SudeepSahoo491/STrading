"""Single-use markers for replay protection (D-139): proof-of-possession identifiers and Play
Integrity tokens are accepted once.

``RedisReplayGuard`` shares the auth rate limiter's Redis (``SET NX EX``); when Redis cannot
answer, the request is refused with ``503`` (fail closed, like ``RedisRateLimiter``), never
allowed through unchecked. ``MemoryReplayGuard`` is for local and test runs only.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Protocol

from redis.asyncio import Redis
from redis.credentials import CredentialProvider
from redis.exceptions import RedisError

from strading.core.errors import AppError, ErrorCode
from strading.core.redis_client import redis_client

logger = logging.getLogger(__name__)


class ReplayGuard(Protocol):
    async def first_use(self, scope: str, marker: str, *, ttl_seconds: int) -> bool:
        """``True`` the first time ``marker`` is seen within ``scope``; ``False`` on a replay."""
        ...

    async def close(self) -> None: ...


def _key(scope: str, marker: str) -> str:
    # The marker is hashed so the store never holds a token or signature verbatim.
    return f"replay:{scope}:{hashlib.sha256(marker.encode('utf-8')).hexdigest()}"


class RedisReplayGuard:
    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float,
        iam_auth: bool = False,
        ca_pem: str | None = None,
        credentials: CredentialProvider | None = None,
    ) -> None:
        self._client: Redis = redis_client(
            url,
            timeout_seconds=timeout_seconds,
            iam_auth=iam_auth,
            ca_pem=ca_pem,
            credentials=credentials,
        )

    async def first_use(self, scope: str, marker: str, *, ttl_seconds: int) -> bool:
        try:
            stored = await self._client.set(_key(scope, marker), "1", ex=ttl_seconds, nx=True)
        except (RedisError, OSError) as exc:
            logger.error(  # noqa: TRY400 - no traceback: the cause is in error_type
                "replay_guard_unavailable", extra={"error_type": type(exc).__name__}
            )
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE) from None
        return bool(stored)

    async def close(self) -> None:
        await self._client.aclose()


class MemoryReplayGuard:
    """In-process; for local and test runs only."""

    def __init__(self) -> None:
        self._seen: dict[str, float] = {}

    async def first_use(self, scope: str, marker: str, *, ttl_seconds: int) -> bool:
        now = time.monotonic()
        if len(self._seen) > 10_000:
            self._seen = {k: v for k, v in self._seen.items() if v > now}
        key = _key(scope, marker)
        expires = self._seen.get(key)
        if expires is not None and expires > now:
            return False
        self._seen[key] = now + ttl_seconds
        return True

    async def close(self) -> None:
        self._seen.clear()
