"""The notification passes of the order-jobs worker (PDF §80; D-078; D-079): project new
authoritative records into the Message Box, then deliver due pushes. Both are idempotent and
safe to run from several workers at once."""

from __future__ import annotations

from strading.db.engine import Database
from strading.notifications.delivery import LoggingPushSender, PushSender, deliver_pending
from strading.notifications.projector import project_pending


async def run_once(db: Database, sender: PushSender | None = None) -> dict[str, int]:
    projected = await project_pending(db)
    delivered = await deliver_pending(db, sender or LoggingPushSender())
    return {
        "notifications_created": projected,
        "push_sent": delivered.sent,
        "push_failed": delivered.failed,
    }
