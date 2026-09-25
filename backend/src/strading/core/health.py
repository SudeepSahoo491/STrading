"""Liveness and readiness endpoints.

* ``GET /health/live``: the process is up. It never touches dependencies.
* ``GET /health/ready``: every configured dependency answered within the timeout.
  Failures return ``503 SERVICE_UNAVAILABLE``. Which check failed and why is logged
  server-side only; the response body carries no dependency or error detail.

The probes are deliberately minimal (``SELECT 1`` / ``PING``). The real database layer
(schemas, roles, sessions) belongs to Phase 2.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter, Request
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from strading.core.config import Settings
from strading.core.envelope import ErrorEnvelope, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

Probe = Callable[[], Awaitable[None]]
Closer = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ReadinessCheck:
    name: str
    probe: Probe


class LiveStatus(StrictModel):
    status: Literal["alive"]


class ReadyStatus(StrictModel):
    status: Literal["ready"]


def _database_probe(url: str) -> tuple[Probe, Closer]:
    engine: AsyncEngine = create_async_engine(url, pool_size=1, max_overflow=1, pool_pre_ping=True)

    async def probe() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return probe, engine.dispose


def _redis_probe(url: str, timeout: float) -> tuple[Probe, Closer]:
    client: Redis = Redis.from_url(url, socket_connect_timeout=timeout, socket_timeout=timeout)

    async def probe() -> None:
        result = client.ping()
        if inspect.isawaitable(result):
            await result

    return probe, client.aclose


def build_readiness_checks(settings: Settings) -> tuple[list[ReadinessCheck], list[Closer]]:
    """Create probes for every dependency configured in ``settings``."""
    checks: list[ReadinessCheck] = []
    closers: list[Closer] = []
    if settings.database_url is not None:
        probe, closer = _database_probe(settings.database_url.get_secret_value())
        checks.append(ReadinessCheck("database", probe))
        closers.append(closer)
    if settings.redis_url is not None:
        probe, closer = _redis_probe(
            settings.redis_url.get_secret_value(), settings.readiness_timeout_seconds
        )
        checks.append(ReadinessCheck("redis", probe))
        closers.append(closer)
    return checks, closers


async def _run_check(check: ReadinessCheck, limit_seconds: float) -> bool:
    try:
        async with asyncio.timeout(limit_seconds):
            await check.probe()
    except Exception as exc:  # noqa: BLE001 - any failure means "not ready"
        logger.warning(
            "readiness_check_failed",
            extra={"check": check.name, "error_type": type(exc).__name__},
        )
        return False
    return True


async def failed_checks(checks: Sequence[ReadinessCheck], limit_seconds: float) -> list[str]:
    results = await asyncio.gather(*(_run_check(check, limit_seconds) for check in checks))
    return [check.name for check, ok in zip(checks, results, strict=True) if not ok]


router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", response_model=SuccessEnvelope[LiveStatus])
async def live() -> SuccessEnvelope[LiveStatus]:
    return success(LiveStatus(status="alive"))


@router.get(
    "/ready",
    response_model=SuccessEnvelope[ReadyStatus],
    responses={503: {"model": ErrorEnvelope, "description": "A dependency is unavailable."}},
)
async def ready(request: Request) -> SuccessEnvelope[ReadyStatus]:
    settings: Settings = request.app.state.settings
    checks: Sequence[ReadinessCheck] = request.app.state.readiness_checks
    if await failed_checks(checks, settings.readiness_timeout_seconds):
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return success(ReadyStatus(status="ready"))
