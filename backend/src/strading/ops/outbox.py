"""Transactional outbox (PDF §58, D-033).

``enqueue_event`` writes the event in the caller's business transaction, so an event exists
if and only if the business change committed. ``dispatch_pending`` publishes pending events
at least once: rows are claimed with ``FOR UPDATE SKIP LOCKED``, so parallel dispatchers never
publish the same event concurrently. Consumers must be idempotent on the event ``id``.

Payloads carry identifiers and non-sensitive facts only. Keys that look like secrets
(password, token, OTP, ...) are rejected outright.

``LoggingPublisher`` is the local publisher. In the cloud the committed transaction itself wakes
the workers through Pub/Sub (``ops.wakeup``, D-127); the rows stay the source of truth.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.core.masking import is_secret_key
from strading.core.request_context import correlation_scope, get_request_id
from strading.db.engine import Database
from strading.db.models.ops import OutboxEvent
from strading.ops.wakeup import note_outbox_event

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 100
DEFAULT_MAX_ATTEMPTS = 10


class OutboxPayloadError(ValueError):
    """The payload contains a key that must never leave the business transaction."""


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    id: uuid.UUID
    aggregate_type: str
    aggregate_id: str
    event_type: str
    payload: dict[str, Any]
    correlation_id: str | None
    attempts: int


class OutboxPublisher(Protocol):
    async def publish(self, message: OutboxMessage) -> None: ...


class LoggingPublisher:
    """Local stand-in for Pub/Sub: logs the event identity, never the payload."""

    async def publish(self, message: OutboxMessage) -> None:
        logger.info(
            "outbox_event_published",
            extra={
                "event_id": str(message.id),
                "event_type": message.event_type,
                "aggregate_type": message.aggregate_type,
                "origin_request_id": message.correlation_id,
            },
        )


@dataclass(frozen=True, slots=True)
class DispatchResult:
    published: int
    failed: int


def _check_payload(payload: Mapping[str, Any], path: str = "") -> None:
    for key, value in payload.items():
        where = f"{path}.{key}" if path else str(key)
        if is_secret_key(str(key)):
            raise OutboxPayloadError(f"Outbox payload must not contain {where!r}.")
        if isinstance(value, Mapping):
            _check_payload(value, where)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping):
                    _check_payload(item, where)


async def enqueue_event(
    session: AsyncSession,
    *,
    aggregate_type: str,
    aggregate_id: str,
    event_type: str,
    payload: Mapping[str, Any],
) -> uuid.UUID:
    """Record an event in the current (business) transaction."""
    _check_payload(payload)
    event_id = uuid7()
    note_outbox_event(session, event_type)
    await session.execute(
        insert(OutboxEvent).values(
            id=event_id,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event_type,
            payload=dict(payload),
            correlation_id=get_request_id(),
        )
    )
    return event_id


async def dispatch_pending(
    db: Database,
    publisher: OutboxPublisher,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> DispatchResult:
    """Publish one batch of pending events. Safe to run from several workers at once."""
    published = failed = 0
    with correlation_scope():
        async with db.transaction() as session:
            rows = (
                (
                    await session.execute(
                        select(OutboxEvent)
                        .where(OutboxEvent.dispatched_at.is_(None))
                        .where(OutboxEvent.attempts < max_attempts)
                        .order_by(OutboxEvent.created_at, OutboxEvent.id)
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                )
                .scalars()
                .all()
            )
            for row in rows:
                message = OutboxMessage(
                    id=row.id,
                    aggregate_type=row.aggregate_type,
                    aggregate_id=row.aggregate_id,
                    event_type=row.event_type,
                    payload=row.payload,
                    correlation_id=row.correlation_id,
                    attempts=row.attempts,
                )
                try:
                    await publisher.publish(message)
                except Exception as exc:  # noqa: BLE001 - any publisher failure is retried
                    failed += 1
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == row.id)
                        .values(attempts=OutboxEvent.attempts + 1, last_error=type(exc).__name__)
                    )
                    logger.warning(
                        "outbox_publish_failed",
                        extra={"event_id": str(row.id), "error_type": type(exc).__name__},
                    )
                else:
                    published += 1
                    await session.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == row.id)
                        .values(dispatched_at=func.now())
                    )
    return DispatchResult(published=published, failed=failed)
