"""Payment screenshots leave the server after their order ends (owner decision D-118).

A screenshot stays for as long as its order is open, however long the seller takes. Once the order
is ``COMPLETED`` or ``CANCELLED``, the order-jobs pass deletes the file after the hours in the
``evidence.retention`` policy, and records it in the append-only
``core.evidence_retention_events``. A rejected order keeps its files, and so does an order with an
open refund case, an open payment-review case or an open Customer Care ticket about it (D-119),
because someone may still have to look at them.

Only the file goes. The UTR, the amounts, the OCR reading and the SHA-256 and perceptual hashes
stay in the database, so a reused UTR or screenshot is still caught.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Final

from sqlalchemy import ColumnElement, exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.engine import Database
from strading.db.models.evidence import (
    OPEN_REVIEW_STATUSES,
    EvidenceFile,
    EvidenceRetentionEvent,
    PaymentReviewCase,
)
from strading.db.models.orders import Order
from strading.db.models.refunds import RefundCase
from strading.db.models.support import TICKET_OPEN, SupportTicket
from strading.orders.policies import EvidenceRetentionPolicy, required
from strading.owned.retention import DeletionStore, StorageDeleteError

logger = logging.getLogger(__name__)

POLICY_KEY: Final = "evidence.retention"
ACTOR: Final = Actor.system("evidence-retention")
PURPOSES: Final = ("PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE")
ENDED: Final = ("COMPLETED", "CANCELLED")
REFUND_CLOSED: Final = ("RESOLVED", "REJECTED")
BATCH: Final = 50
LOCK_KEY: Final = 0x5354_5244_4556_4431  # "STRDEVD1": serializes the passes


def evidence_deleted() -> ColumnElement[bool]:
    """True for an evidence file whose stored object was deleted."""
    return exists().where(
        EvidenceRetentionEvent.evidence_file_id == EvidenceFile.id,
        EvidenceRetentionEvent.event_type == "DELETED",
    )


async def evidence_retention_pass(db: Database, store: DeletionStore | None) -> dict[str, int]:
    """Delete the screenshots whose time has passed. Without a store nothing happens."""
    counts = {"evidence_deleted": 0, "evidence_delete_failed": 0}
    if store is None:
        return counts
    attempts = (
        select(func.count())
        .select_from(EvidenceRetentionEvent)
        .where(EvidenceRetentionEvent.evidence_file_id == EvidenceFile.id)
        .scalar_subquery()
    )
    async with db.transaction() as session:
        if not (await session.execute(select(func.pg_try_advisory_xact_lock(LOCK_KEY)))).scalar():
            return counts
        policy = (await required(session, POLICY_KEY, EvidenceRetentionPolicy)).value
        ended_at = func.coalesce(Order.completed_at, Order.cancelled_at)
        open_refund = exists().where(
            RefundCase.order_id == Order.id, RefundCase.status.not_in(REFUND_CLOSED)
        )
        # D-119: nor while a payment case or a Customer Care ticket about the order is open.
        open_case = exists().where(
            PaymentReviewCase.order_id == Order.id,
            PaymentReviewCase.status.in_(OPEN_REVIEW_STATUSES),
        )
        open_ticket = exists().where(
            SupportTicket.related_order_id == Order.id, SupportTicket.status.in_(TICKET_OPEN)
        )
        rows = (
            await session.execute(
                select(
                    EvidenceFile.id,
                    EvidenceFile.bucket,
                    EvidenceFile.object_key,
                    attempts.label("attempts"),
                )
                .join(Order, Order.id == EvidenceFile.order_id)
                .where(
                    EvidenceFile.purpose.in_(PURPOSES),
                    Order.status.in_(ENDED),
                    ended_at <= func.now() - timedelta(hours=policy.delete_after_hours),
                    ~open_refund,
                    ~open_case,
                    ~open_ticket,
                    ~evidence_deleted(),
                )
                .order_by(EvidenceFile.id)
                .limit(BATCH)
            )
        ).all()
        for row in rows:
            attempt = int(row.attempts) + 1
            try:
                existed = await store.delete(row.bucket, row.object_key)
            except StorageDeleteError:
                await session.execute(
                    pg_insert(EvidenceRetentionEvent).values(
                        id=uuid7(),
                        evidence_file_id=row.id,
                        event_type="DELETE_FAILED",
                        attempt_no=attempt,
                        error="STORAGE_ERROR",
                    )
                )
                counts["evidence_delete_failed"] += 1
                logger.warning("evidence_delete_failed", extra={"evidence_file_id": str(row.id)})
                continue
            await session.execute(
                pg_insert(EvidenceRetentionEvent).values(
                    id=uuid7(), evidence_file_id=row.id, event_type="DELETED", attempt_no=attempt
                )
            )
            await record_audit(
                session,
                actor=ACTOR,
                action="evidence.file_deleted",
                resource_type="evidence_file",
                resource_id=str(row.id),
                after={"event": "DELETED", "attempt": attempt, "object_existed": existed},
                reason="The order ended and its retention time passed (D-118).",
            )
            counts["evidence_deleted"] += 1
    return counts
