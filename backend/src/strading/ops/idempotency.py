"""Idempotency keys for money, entitlement and evidence mutations (PDF §57).

Design: the key is **claimed inside the business transaction**. ``INSERT ... ON CONFLICT DO
NOTHING`` on ``UNIQUE(principal_id, endpoint, idempotency_key)`` means:

* first request: the row is inserted, the operation runs, the response is stored on the row,
  and everything commits together (or nothing does);
* a concurrent duplicate blocks on the unique index until the first transaction finishes,
  then sees the committed row and **replays the stored response** (identical body, plus an
  ``Idempotent-Replayed: true`` header). If the first transaction rolled back, the duplicate
  simply runs;
* the same key with a different request body is rejected with ``IDEMPOTENCY_KEY_REUSED``;
* a duplicate that waits longer than ``lock_timeout`` gets ``CONFLICT_STATE`` and may retry.

Errors raised by the operation roll the claim back too, so a failed request never consumes
its key. Stored responses are kept for the retention period (settings); a cleanup job purges
expired rows later.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request
from pydantic import BaseModel
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from strading.core.envelope import ErrorDetail, success
from strading.core.errors import AppError, ErrorCode
from strading.db.engine import Database
from strading.db.models.ops import IdempotencyKey

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAYED_HEADER = "Idempotent-Replayed"
_LOCK_NOT_AVAILABLE = "55P03"

PrincipalResolver = Callable[[Request], Awaitable[str]]


class CanonicalJSONResponse(JSONResponse):
    """Sorted keys, so the first response and every replay are byte-for-byte identical
    (PostgreSQL JSONB does not preserve key order)."""

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class IdempotentOutcome:
    """What the operation produced: an HTTP status and the envelope ``data``."""

    status_code: int
    data: Any


def fingerprint_request(method: str, endpoint: str, body: bytes) -> str:
    """SHA-256 over method, logical endpoint and the canonical JSON body."""
    try:
        canonical = json.dumps(
            json.loads(body), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    except ValueError:
        canonical = body
    digest = hashlib.sha256()
    for part in (method.upper().encode(), b"\n", endpoint.encode(), b"\n", canonical):
        digest.update(part)
    return digest.hexdigest()


def _serialize(data: Any) -> Any:
    return data.model_dump(mode="json") if isinstance(data, BaseModel) else data


class IdempotencyGuard:
    def __init__(
        self,
        db: Database,
        *,
        principal_id: str,
        endpoint: str,
        key: uuid.UUID,
        fingerprint: str,
        retention: timedelta,
        lock_timeout_ms: int = 10_000,
    ) -> None:
        self._db = db
        self._principal_id = principal_id
        self._endpoint = endpoint
        self._key = key
        self._fingerprint = fingerprint
        self._retention = retention
        self._lock_timeout_ms = int(lock_timeout_ms)

    async def run(
        self, operation: Callable[[AsyncSession], Awaitable[IdempotentOutcome]]
    ) -> JSONResponse:
        try:
            async with self._db.transaction() as session:
                # set_config(..., true) is SET LOCAL with a bound parameter (no SQL building).
                await session.execute(
                    text("SELECT set_config('lock_timeout', :value, true)"),
                    {"value": f"{self._lock_timeout_ms}ms"},
                )
                claimed = await self._claim(session)
                if claimed is None:
                    return await self._replay(session)
                outcome = await operation(session)
                body = success(_serialize(outcome.data)).model_dump(mode="json")
                await session.execute(
                    update(IdempotencyKey)
                    .where(IdempotencyKey.id == claimed)
                    .values(
                        response_status=outcome.status_code,
                        response_body=body,
                        completed_at=func.now(),
                    )
                )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                raise AppError(
                    ErrorCode.CONFLICT_STATE,
                    "The same request is still being processed. Please retry shortly.",
                ) from exc
            raise
        return CanonicalJSONResponse(status_code=outcome.status_code, content=body)

    async def _claim(self, session: AsyncSession) -> uuid.UUID | None:
        statement = (
            pg_insert(IdempotencyKey)
            .values(
                principal_id=self._principal_id,
                endpoint=self._endpoint,
                idempotency_key=self._key,
                request_fingerprint=self._fingerprint,
                expires_at=datetime.now(UTC) + self._retention,
            )
            .on_conflict_do_nothing(index_elements=["principal_id", "endpoint", "idempotency_key"])
            .returning(IdempotencyKey.id)
        )
        return (await session.execute(statement)).scalar_one_or_none()

    async def _replay(self, session: AsyncSession) -> JSONResponse:
        existing = (
            await session.execute(
                select(
                    IdempotencyKey.request_fingerprint,
                    IdempotencyKey.response_status,
                    IdempotencyKey.response_body,
                ).where(
                    IdempotencyKey.principal_id == self._principal_id,
                    IdempotencyKey.endpoint == self._endpoint,
                    IdempotencyKey.idempotency_key == self._key,
                )
            )
        ).one()
        if existing.request_fingerprint != self._fingerprint:
            raise AppError(ErrorCode.IDEMPOTENCY_KEY_REUSED)
        if existing.response_status is None or existing.response_body is None:
            # Unreachable with same-transaction claims; kept as a fail-closed guard.
            raise AppError(ErrorCode.CONFLICT_STATE)
        return CanonicalJSONResponse(
            status_code=existing.response_status,
            content=existing.response_body,
            headers={REPLAYED_HEADER: "true"},
        )


def _parse_key(raw: str | None) -> uuid.UUID:
    location = f"header.{IDEMPOTENCY_HEADER}"
    if raw is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=location, type="missing")]
        )
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, details=[ErrorDetail(loc=location, type="uuid_parsing")]
        ) from None


def idempotency(
    endpoint: str, principal: PrincipalResolver, *, scope_to_path: bool = False
) -> Callable[[Request], Awaitable[IdempotencyGuard]]:
    """FastAPI dependency factory. ``principal`` resolves the authenticated caller (P3).

    ``scope_to_path`` (P4): for endpoints whose path names the object (``/products/{id}/...``),
    the request path is part of the fingerprint, so a key reused on another object's path is
    ``IDEMPOTENCY_KEY_REUSED`` instead of a replay of the other object's response.
    """

    async def dependency(request: Request) -> IdempotencyGuard:
        # Authenticate first: an anonymous caller learns nothing about the key rules (P3).
        principal_id = await principal(request)
        key = _parse_key(request.headers.get(IDEMPOTENCY_HEADER))
        db: Database | None = getattr(request.app.state, "db", None)
        if db is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        settings = request.app.state.settings
        return IdempotencyGuard(
            db,
            principal_id=principal_id,
            endpoint=endpoint,
            key=key,
            fingerprint=fingerprint_request(
                request.method,
                f"{endpoint} {request.url.path}" if scope_to_path else endpoint,
                await request.body(),
            ),
            retention=timedelta(hours=settings.idempotency_retention_hours),
        )

    return dependency
