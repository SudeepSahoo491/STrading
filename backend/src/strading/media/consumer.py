"""Idempotent, leased claims of outbox events (D-047 item 10; D-048 item 2).

Until Pub/Sub arrives (P12) the media-processor polls ``ops.media_events`` (the
``upload.received`` rows of the outbox) and records its progress in ``ops.event_consumptions``:

* **claim**: one ``INSERT … ON CONFLICT DO UPDATE … RETURNING`` takes an event that is new,
  or whose lease has expired, with a fresh lease token. Two workers can never hold the same
  event: the loser's statement returns nothing.
* **complete**: the result is committed in the same transaction that marks the consumption
  ``DONE``, and only while the lease token still matches (``FOR UPDATE``). Delivery is at least
  once; the effect happens once.
* **retry**: a transient failure releases the lease and makes the event claimable again after
  a backoff (the lease expiry doubles as the retry time).
* **fail**: after the maximum number of attempts the consumption is ``FAILED``.

The general outbox dispatcher keeps publishing the same events independently.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.db.engine import Database

CONSUMER = "media-processor"

_CLAIM = text(
    """
    WITH candidate AS (
        SELECT e.id FROM ops.media_events e
        LEFT JOIN ops.event_consumptions c
               ON c.consumer = :consumer AND c.event_id = e.id
        WHERE c.event_id IS NULL
           OR (c.status = 'PROCESSING' AND c.lease_expires_at < now())
        ORDER BY e.created_at
        LIMIT 1
    )
    INSERT INTO ops.event_consumptions
        (consumer, event_id, status, attempts, lease_token, lease_expires_at)
    SELECT :consumer, id, 'PROCESSING', 1, :token, now() + make_interval(secs => :lease)
    FROM candidate
    ON CONFLICT (consumer, event_id) DO UPDATE
        SET attempts = ops.event_consumptions.attempts + 1,
            lease_token = EXCLUDED.lease_token,
            lease_expires_at = EXCLUDED.lease_expires_at,
            updated_at = now()
        WHERE ops.event_consumptions.status = 'PROCESSING'
          AND ops.event_consumptions.lease_expires_at < now()
    RETURNING event_id, attempts
    """
)


@dataclass(frozen=True, slots=True)
class Claim:
    event_id: uuid.UUID
    lease_token: uuid.UUID
    attempts: int
    payload: dict[str, Any]
    correlation_id: str | None


class EventConsumer:
    def __init__(self, db: Database, *, lease: timedelta, consumer: str = CONSUMER) -> None:
        self._db = db
        self._lease = lease
        self._consumer = consumer

    async def claim(self) -> Claim | None:
        token = uuid.uuid4()
        async with self._db.transaction() as session:
            row = (
                await session.execute(
                    _CLAIM,
                    {
                        "consumer": self._consumer,
                        "token": token,
                        "lease": self._lease.total_seconds(),
                    },
                )
            ).one_or_none()
            if row is None:
                return None
            event = (
                await session.execute(
                    text("SELECT payload, correlation_id FROM ops.media_events WHERE id = :id"),
                    {"id": row.event_id},
                )
            ).one()
        return Claim(
            row.event_id, token, int(row.attempts), dict(event.payload), event.correlation_id
        )

    async def holds(self, session: AsyncSession, claim: Claim) -> bool:
        """Lock the consumption row; ``True`` while this claim still owns the lease."""
        owned = (
            await session.execute(
                text(
                    "SELECT 1 FROM ops.event_consumptions WHERE consumer = :consumer "
                    "AND event_id = :event AND lease_token = :token AND status = 'PROCESSING' "
                    "FOR UPDATE"
                ),
                {"consumer": self._consumer, "event": claim.event_id, "token": claim.lease_token},
            )
        ).one_or_none()
        return owned is not None

    async def finish(
        self,
        session: AsyncSession,
        claim: Claim,
        *,
        status: str = "DONE",
        error_type: str | None = None,
    ) -> None:
        await session.execute(
            text(
                "UPDATE ops.event_consumptions SET status = :status, lease_token = NULL, "
                "lease_expires_at = NULL, last_error_type = :error, completed_at = now(), "
                "updated_at = now() WHERE consumer = :consumer AND event_id = :event "
                "AND lease_token = :token"
            ),
            {
                "status": status,
                "error": error_type,
                "consumer": self._consumer,
                "event": claim.event_id,
                "token": claim.lease_token,
            },
        )

    async def retry_later(self, claim: Claim, *, delay: timedelta, error_type: str) -> None:
        async with self._db.transaction() as session:
            await session.execute(
                text(
                    "UPDATE ops.event_consumptions SET lease_token = NULL, "
                    "lease_expires_at = now() + make_interval(secs => :delay), "
                    "last_error_type = :error, updated_at = now() "
                    "WHERE consumer = :consumer AND event_id = :event AND lease_token = :token"
                ),
                {
                    "delay": delay.total_seconds(),
                    "error": error_type[:64],
                    "consumer": self._consumer,
                    "event": claim.event_id,
                    "token": claim.lease_token,
                },
            )
