"""Push delivery of the pushable §80 notifications (owner decisions D-078; D-079).

Each pushable notification has one ``ops.notification_deliveries`` row. A delivery pass claims
due rows with ``FOR UPDATE SKIP LOCKED`` (parallel workers never send the same row), sends
through a ``PushSender``, and records the outcome in the same transaction: ``SENT`` once, or a
retry with backoff, or ``DEAD`` after the maximum attempts. Every outcome is audited.

The push text is the notification's template title and body only: no amount, UTR, account or
fraud detail ever reaches a push provider (§80). No Firebase resources exist yet, so the only
sender is ``LoggingPushSender`` (local development): it logs the notification ID and template
code and nothing else. The FCM sender and the device tokens it needs arrive with P11/P12.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Final, Protocol

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.db.engine import Database
from strading.db.models.identity import User
from strading.db.models.notifications import Notification, NotificationDelivery

logger = logging.getLogger(__name__)

ACTOR: Final = Actor.system("notifier")
MAX_ATTEMPTS: Final = 5
DEFAULT_BATCH: Final = 100


@dataclass(frozen=True, slots=True)
class PushMessage:
    """Exactly what may leave the backend for a push: identifiers and template text."""

    notification_id: str
    user_id: str
    template_code: str
    title: str
    body: str


class PushSender(Protocol):
    name: str

    async def send(self, message: PushMessage) -> None: ...


class LoggingPushSender:
    """Local stand-in for FCM: logs the notification identity, never its text or recipient."""

    name = "LOCAL_LOG"

    async def send(self, message: PushMessage) -> None:
        logger.info(
            "push_notification_logged",
            extra={"notification_id": message.notification_id, "template": message.template_code},
        )


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    sent: int
    failed: int


async def _audit(
    session: AsyncSession, notification_public_id: str, status: str, error: str | None
) -> None:
    await record_audit(
        session,
        actor=ACTOR,
        action=f"notification.push_{status.lower()}",
        resource_type="notification",
        resource_id=notification_public_id,
        after={"status": status, "error": error},
    )


async def deliver_pending(
    db: Database, sender: PushSender, *, batch: int = DEFAULT_BATCH
) -> DeliveryResult:
    sent = failed = 0
    async with db.transaction() as session:
        rows = (
            await session.execute(
                select(
                    NotificationDelivery.id,
                    NotificationDelivery.attempts,
                    Notification.public_id,
                    Notification.template_code,
                    Notification.title,
                    Notification.body,
                    User.public_id.label("user_public_id"),
                )
                .join(Notification, Notification.id == NotificationDelivery.notification_id)
                .join(User, User.id == Notification.user_id)
                .where(
                    NotificationDelivery.status.in_(("PENDING", "FAILED")),
                    NotificationDelivery.next_attempt_at <= func.now(),
                )
                .order_by(NotificationDelivery.next_attempt_at)
                .limit(batch)
                .with_for_update(of=NotificationDelivery, skip_locked=True)
            )
        ).all()
        for row in rows:
            attempts = row.attempts + 1
            message = PushMessage(
                notification_id=row.public_id,
                user_id=row.user_public_id,
                template_code=row.template_code,
                title=row.title,
                body=row.body,
            )
            try:
                await sender.send(message)
            except Exception as exc:  # noqa: BLE001 - any sender failure is retried
                failed += 1
                status = "DEAD" if attempts >= MAX_ATTEMPTS else "FAILED"
                delay = timedelta(seconds=min(3600, 30 * 2 ** (attempts - 1)))
                await session.execute(
                    update(NotificationDelivery)
                    .where(NotificationDelivery.id == row.id)
                    .values(
                        status=status,
                        attempts=attempts,
                        last_error_type=type(exc).__name__[:64],
                        next_attempt_at=func.now() + delay,
                        updated_at=func.now(),
                    )
                )
                await _audit(session, row.public_id, status, type(exc).__name__)
                continue
            sent += 1
            await session.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.id == row.id)
                .values(
                    status="SENT",
                    provider=sender.name,
                    attempts=attempts,
                    sent_at=func.now(),
                    updated_at=func.now(),
                )
            )
            await _audit(session, row.public_id, "SENT", None)
    return DeliveryResult(sent=sent, failed=failed)
