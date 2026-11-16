"""Liveness and readiness endpoints.

* ``GET /health/live``: the process is up. It never touches dependencies.
* ``GET /health/ready``: every configured dependency answered within the timeout.
  Failures return ``503 SERVICE_UNAVAILABLE``. Which check failed and why is logged
  server-side only; the response body carries no dependency or error detail.

The probes are deliberately minimal (``SELECT 1`` / ``PING``). The database probe reuses the
application's shared ``Database`` engine, so readiness never opens a second pool.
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

from strading.core.client_ip import client_ip
from strading.core.config import Settings
from strading.core.envelope import ErrorEnvelope, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.core.redis_client import redis_client
from strading.db.engine import Database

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


def _redis_probe(settings: Settings, url: str) -> tuple[Probe, Closer]:
    client: Redis = redis_client(
        url,
        timeout_seconds=settings.readiness_timeout_seconds,
        iam_auth=settings.redis_iam_auth,
        ca_pem=settings.redis_ca_pem,
    )

    async def probe() -> None:
        result = client.ping()
        if inspect.isawaitable(result):
            await result

    return probe, client.aclose


def build_readiness_checks(
    settings: Settings, db: Database | None
) -> tuple[list[ReadinessCheck], list[Closer]]:
    """Create probes for every configured dependency. ``db`` is the app's shared engine."""
    checks: list[ReadinessCheck] = []
    closers: list[Closer] = []
    if db is not None:
        checks.append(ReadinessCheck("database", db.ping))
    if settings.redis_url is not None:
        probe, closer = _redis_probe(settings, settings.redis_url.get_secret_value())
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
    # F2 (2026-11-16): this request arrived through the real proxies, so the configured hop
    # count must resolve its client address. If it doesn't, every per-IP limit is silently off;
    # the candidate check then refuses the revision instead of serving traffic without them.
    # Cloud Run's own probes and the uptime check use /health/live, never this route.
    if settings.trusted_proxy_hops and client_ip(request, settings.trusted_proxy_hops) is None:
        logger.warning(
            "readiness_check_failed",
            extra={"check": "client_ip", "error_type": "TrustedProxyHopsMismatch"},
        )
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return success(ReadyStatus(status="ready"))
