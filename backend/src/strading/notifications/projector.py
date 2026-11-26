"""The notification projector (PDF §80; owner decisions D-078; D-079).

It turns authoritative records into Message Box entries, keeping the existing outbox model
(D-033): producers only write their business records and outbox events, and this worker pass
(the order-jobs worker, admin database role) derives the notifications.

Sources:

* **Outbox events** of the §80 kinds (orders and payments, reports, listing decisions, support
  replies, security, commissions, promotions, penalties, refunds). Each event is recorded in
  ``ops.event_consumptions`` under the ``notifier`` consumer once projected.
* **Behaviour events** (every point increase and decrease, owner D-078) and **reward entries**
  (every purchase reward, sale reward and adjustment), read from their append-only ledgers.

Only records created after the ``notifier`` watermark (the P9 migration) are projected, so no
history floods the Message Box. Every notification is unique per recipient and source
(``UNIQUE(user_id, source_type, source_ref)``): a replay, a retry or two concurrent passes never
duplicate one. A pushable notification gets exactly one push delivery row.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import String, and_, cast, exists, func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import new_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.behaviour import BehaviourEvent
from strading.db.models.conduct import ContentReport
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.notifications import Notification, NotificationDelivery
from strading.db.models.ops import EventConsumption, OutboxEvent
from strading.db.models.orders import Order
from strading.db.models.products import Product
from strading.db.models.referrals import ReferralCommission
from strading.db.models.refunds import RefundCase
from strading.db.models.rewards import RewardLedgerEntry
from strading.db.models.support import SupportTicket
from strading.domain.money import format_inr_with_paise, money_json
from strading.notifications.templates import (
    AMOUNT_TEMPLATES,
    EXACT_AMOUNT_TEMPLATES,
    SYSTEM_TEMPLATES,
    TEMPLATE_VERSION,
)

logger = logging.getLogger(__name__)

CONSUMER: Final = "notifier"
DEFAULT_BATCH: Final = 200
OUTBOX_TYPES: Final = frozenset(
    {
        "order.status_changed",
        "payment.verification_held",
        "payment.additional_evidence_requested",
        "payment.underpaid",
        "seller.evidence_overdue",
        "product.moderated",
        "product.reported",
        "report.case_closed",
        "listing.blocked",
        "listing.ended_cancellations",  # D-155: the third buyer cancellation ended the listing
        "listing.ended_unsold",  # D-156: nobody bought it within its time for sale
        "support.reply_posted",
        "user.new_device_sign_in",
        "user.session_replaced",
        "payment_destination.changed",  # D-130: no SMS step-up, so the owner is told
        "user.website_password_recovered",  # Q-072: always told, with the recovery hold
        "referral.commission_confirmed",
        "referral.milestone_claimed",
        "promotion.bonus_claimed",  # D-124; a grant alone is no longer announced
        "penalty.applied",
        "refund.obligation_recorded",
        "behaviour.intervention_case_opened",
        "referral.accountability_case_opened",
        "refund.case_opened",
        "refund.case_resolved",
        "refund.case_rejected",
    }
)
# order.status_changed "to" → (buyer template, seller template)
_ORDER_TEMPLATES: Final[dict[str, tuple[str | None, str | None]]] = {
    "AWAITING_SELLER_EVIDENCE": (
        "PAYMENT_EVIDENCE_SUBMITTED_BUYER",
        "PAYMENT_EVIDENCE_SUBMITTED_SELLER",
    ),
    "VERIFYING": ("VERIFICATION_PENDING", "VERIFICATION_PENDING"),
    "UNDER_REVIEW": ("PAYMENT_UNDER_REVIEW", "PAYMENT_UNDER_REVIEW"),
    "COMPLETED": ("PAYMENT_VERIFIED", "PRODUCT_SOLD"),
    "REJECTED": ("PAYMENT_FAILED", "PAYMENT_FAILED"),
}
_REWARD_TEMPLATES: Final = {
    "PURCHASE_REWARD": "PURCHASE_REWARD_ADDED",
    "SELLER_EVIDENCE_REWARD": "SALE_REWARD_ADDED",
    "ADJUSTMENT": "REWARD_ADJUSTED",
    "REVERSAL": "REWARD_ADJUSTED",
}


@dataclass(frozen=True, slots=True)
class Planned:
    user_id: uuid.UUID
    template: str
    target_type: str | None = None
    target_public_id: str | None = None
    note: str | None = None  # the staff reason, added to the template's text
    amount_paise: int | None = None  # the user's own claimed amount (AMOUNT_TEMPLATES, D-124)


async def _watermark(session: AsyncSession) -> datetime | None:
    row = await session.execute(
        text("SELECT starts_at FROM ops.projection_watermarks WHERE consumer = :c"),
        {"c": CONSUMER},
    )
    value: datetime | None = row.scalar_one_or_none()
    return value


async def _order_parties(session: AsyncSession, order_public_id: str) -> Any:
    return (
        await session.execute(
            select(Order.buyer_user_id, Order.seller_user_id).where(
                Order.public_id == order_public_id
            )
        )
    ).one_or_none()


async def _user(session: AsyncSession, user_public_id: str) -> uuid.UUID | None:
    return (
        await session.execute(select(User.id).where(User.public_id == user_public_id))
    ).scalar_one_or_none()


async def _plan(session: AsyncSession, event: OutboxEvent) -> list[Planned]:  # noqa: PLR0911, PLR0912, PLR0915
    """Recipients and templates for one outbox event (an empty list projects nothing)."""
    payload: dict[str, Any] = event.payload or {}
    kind = event.event_type
    if kind in {
        "order.status_changed",
        "payment.verification_held",
        "payment.additional_evidence_requested",
        "payment.underpaid",
        "seller.evidence_overdue",
        "seller.late_window_closed",
    }:
        order_id = str(payload.get("order_id") or event.aggregate_id)
        parties = await _order_parties(session, order_id)
        if parties is None:
            return []
        target = ("ORDER", order_id)
        if kind == "order.status_changed":
            buyer_template, seller_template = _ORDER_TEMPLATES.get(
                str(payload.get("to")), (None, None)
            )
            planned = []
            if buyer_template:
                planned.append(Planned(parties.buyer_user_id, buyer_template, *target))
            if seller_template:
                planned.append(Planned(parties.seller_user_id, seller_template, *target))
            return planned
        if kind == "payment.verification_held":
            return [
                Planned(parties.buyer_user_id, "VERIFICATION_HELD", *target),
                Planned(parties.seller_user_id, "VERIFICATION_HELD", *target),
            ]
        if kind == "payment.additional_evidence_requested":
            party = str(payload.get("party"))
            user = parties.buyer_user_id if party == "BUYER" else parties.seller_user_id
            return [Planned(user, "ADDITIONAL_EVIDENCE_REQUIRED", *target)]
        if kind == "payment.underpaid":
            return [Planned(parties.buyer_user_id, "PAYMENT_UNDERPAID", *target)]
        if kind == "seller.late_window_closed":
            return [
                Planned(parties.buyer_user_id, "SELLER_LATE_WINDOW_CLOSED_BUYER", *target),
                Planned(parties.seller_user_id, "SELLER_LATE_WINDOW_CLOSED_SELLER", *target),
            ]
        return [Planned(parties.seller_user_id, "SELLER_EVIDENCE_OVERDUE", *target)]
    if kind == "product.moderated":
        product = (
            await session.execute(
                select(Product.creator_user_id).where(Product.public_id == event.aggregate_id)
            )
        ).scalar_one_or_none()
        decision = str(payload.get("decision"))
        if product is None or decision not in {"APPROVED", "REJECTED"}:
            return []
        template = "LISTING_APPROVED" if decision == "APPROVED" else "LISTING_REJECTED"
        if template == "LISTING_APPROVED" and payload.get("automatic") is True:
            # D-155 (owner): an automatic approval is complete news; the message opens nothing.
            return [Planned(product, template)]
        return [Planned(product, template, "PRODUCT", event.aggregate_id)]
    if kind == "listing.blocked":
        seller = (
            await session.execute(
                select(Listing.seller_user_id).where(Listing.public_id == event.aggregate_id)
            )
        ).scalar_one_or_none()
        if seller is None:
            return []
        reason = str(payload.get("reason") or "")
        return [Planned(seller, "LISTING_BLOCKED", "LISTING", event.aggregate_id, reason)]
    if kind == "listing.ended_cancellations":
        seller = (
            await session.execute(
                select(Listing.seller_user_id).where(Listing.public_id == event.aggregate_id)
            )
        ).scalar_one_or_none()
        if seller is None:
            return []
        summary = str(payload.get("summary") or "")
        template = "LISTING_ENDED_CANCELLATIONS"
        if payload.get("product_deleted") is True:
            template += "_DELETED"
        return [Planned(seller, template, "LISTING", event.aggregate_id, summary)]
    if kind == "listing.ended_unsold":
        seller = (
            await session.execute(
                select(Listing.seller_user_id).where(Listing.public_id == event.aggregate_id)
            )
        ).scalar_one_or_none()
        if seller is None:
            return []
        template = "LISTING_ENDED_UNSOLD"
        if payload.get("product_deleted") is True:
            template += "_DELETED"
        return [Planned(seller, template, "LISTING", event.aggregate_id)]
    if kind in {"product.reported", "report.case_closed"}:
        report_ids = payload.get("report_ids") or [payload.get("report_id")]
        rows = (
            await session.execute(
                select(ContentReport.public_id, ContentReport.reporter_user_id).where(
                    ContentReport.public_id.in_([str(r) for r in report_ids if r])
                )
            )
        ).all()
        template = "REPORT_RECEIVED" if kind == "product.reported" else "REPORT_RESOLVED"
        return [Planned(row.reporter_user_id, template, "REPORT", row.public_id) for row in rows]
    if kind == "support.reply_posted":
        ticket = (
            await session.execute(
                select(SupportTicket.user_id).where(SupportTicket.public_id == event.aggregate_id)
            )
        ).scalar_one_or_none()
        return (
            []
            if ticket is None
            else [Planned(ticket, "SUPPORT_REPLY", "TICKET", event.aggregate_id)]
        )
    if kind == "referral.commission_confirmed":
        referrer = (
            await session.execute(
                select(ReferralCommission.referrer_user_id).where(
                    ReferralCommission.public_id == event.aggregate_id
                )
            )
        ).scalar_one_or_none()
        return [] if referrer is None else [Planned(referrer, "COMMISSION_CONFIRMED")]
    if kind.startswith("refund.case_"):
        refund = (
            await session.execute(
                select(RefundCase.buyer_user_id, RefundCase.seller_user_id).where(
                    RefundCase.public_id == event.aggregate_id
                )
            )
        ).one_or_none()
        if refund is None:
            return []
        target = ("REFUND", event.aggregate_id)
        if kind == "refund.case_opened":
            return [Planned(refund.buyer_user_id, "REFUND_CASE_OPENED", *target)]
        template = (
            "REFUND_CASE_RESOLVED" if kind == "refund.case_resolved" else ("REFUND_CASE_REJECTED")
        )
        return [
            Planned(refund.buyer_user_id, template, *target),
            Planned(refund.seller_user_id, template, *target),
        ]
    if kind == "promotion.bonus_claimed":
        # Owner D-124: "You have claimed ₹X…", leading to the bonus rule book in the app.
        claimant = await _user(session, str(payload.get("user_id") or ""))
        amount = payload.get("amount_paise")
        if claimant is None or not isinstance(amount, int) or amount <= 0:
            return []
        return [
            Planned(
                claimant,
                "PROMOTION_BONUS_CLAIMED",
                "BONUS_RULES",
                event.aggregate_id,
                amount_paise=amount,
            )
        ]
    # Events whose aggregate (or payload) names the recipient user.
    user_public = str(payload.get("user_id") or event.aggregate_id)
    user = await _user(session, user_public)
    if user is None:
        return []
    user_template = {
        "user.new_device_sign_in": "ACCOUNT_SECURITY_ALERT",
        "user.session_replaced": "SESSION_REPLACED_ALERT",
        "payment_destination.changed": "PAYMENT_DESTINATION_CHANGED",
        "user.website_password_recovered": "PASSWORD_RECOVERED_ALERT",  # nosec B105 - a template name
        "referral.milestone_claimed": "MILESTONE_CLAIMED",
        "penalty.applied": "ACCOUNT_OBLIGATION_RECORDED",
        "refund.obligation_recorded": "ACCOUNT_OBLIGATION_RECORDED",
        "behaviour.intervention_case_opened": "ACCOUNT_RESTRICTED",
        "referral.accountability_case_opened": "ACCOUNT_RESTRICTED",
    }.get(kind)
    return [] if user_template is None else [Planned(user, user_template)]


async def insert_notification(
    session: AsyncSession,
    *,
    planned: Planned,
    source_type: str,
    source_ref: str,
) -> uuid.UUID | None:
    """Insert one system notification (and its push delivery when pushable). Returns its ID, or
    ``None`` when this recipient already has the notification for this source."""
    template = SYSTEM_TEMPLATES[planned.template]
    title, body = template.title, template.body
    if planned.template in AMOUNT_TEMPLATES:
        if planned.amount_paise is None:
            return None
        amount = (
            format_inr_with_paise(planned.amount_paise)
            if planned.template in EXACT_AMOUNT_TEMPLATES
            else money_json(planned.amount_paise)["display"]
        )
        title, body = title.format(amount=amount), body.format(amount=amount)
    notification_id = uuid7()
    inserted = (
        await session.execute(
            pg_insert(Notification)
            .values(
                id=notification_id,
                public_id=new_public_id("NTF"),
                user_id=planned.user_id,
                category=template.category,
                kind="SYSTEM",
                template_code=planned.template,
                template_version=TEMPLATE_VERSION,
                title=title,
                body=f"{body}\n\nReason: {planned.note}" if planned.note else body,
                target_type=planned.target_type,
                target_public_id=planned.target_public_id,
                source_type=source_type,
                source_ref=source_ref,
                push_eligible=template.push,
            )
            .on_conflict_do_nothing(index_elements=["user_id", "source_type", "source_ref"])
            .returning(Notification.id)
        )
    ).scalar_one_or_none()
    if inserted is not None and template.push:
        await session.execute(
            pg_insert(NotificationDelivery)
            .values(id=uuid7(), notification_id=inserted, channel="PUSH")
            .on_conflict_do_nothing(index_elements=["notification_id", "channel"])
        )
    return inserted


async def _project_outbox(session: AsyncSession, since: datetime, batch: int) -> int:
    consumed = exists().where(
        EventConsumption.consumer == CONSUMER, EventConsumption.event_id == OutboxEvent.id
    )
    events = (
        (
            await session.execute(
                select(OutboxEvent)
                .where(
                    OutboxEvent.event_type.in_(OUTBOX_TYPES),
                    OutboxEvent.created_at >= since,
                    ~consumed,
                )
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                .limit(batch)
            )
        )
        .scalars()
        .all()
    )
    created = 0
    for event in events:
        for planned in await _plan(session, event):
            if await insert_notification(
                session, planned=planned, source_type="OUTBOX_EVENT", source_ref=str(event.id)
            ):
                created += 1
        await session.execute(
            pg_insert(EventConsumption)
            .values(
                consumer=CONSUMER,
                event_id=event.id,
                status="DONE",
                attempts=1,
                completed_at=func.now(),
            )
            .on_conflict_do_nothing(index_elements=["consumer", "event_id"])
        )
    return created


async def _project_behaviour(session: AsyncSession, since: datetime, batch: int) -> int:
    projected = exists().where(
        Notification.user_id == BehaviourEvent.user_id,
        Notification.source_type == "BEHAVIOUR_EVENT",
        Notification.source_ref == cast(BehaviourEvent.id, String),
    )
    rows = (
        await session.execute(
            select(BehaviourEvent.id, BehaviourEvent.user_id, BehaviourEvent.points_change_tenths)
            .where(
                BehaviourEvent.created_at >= since,
                BehaviourEvent.points_change_tenths != 0,
                ~projected,
            )
            .order_by(BehaviourEvent.created_at, BehaviourEvent.id)
            .limit(batch)
        )
    ).all()
    created = 0
    for row in rows:
        template = (
            "BEHAVIOUR_POINTS_INCREASED"
            if row.points_change_tenths > 0
            else "BEHAVIOUR_POINTS_DECREASED"
        )
        if await insert_notification(
            session,
            planned=Planned(row.user_id, template),
            source_type="BEHAVIOUR_EVENT",
            source_ref=str(row.id),
        ):
            created += 1
    return created


async def _project_rewards(session: AsyncSession, since: datetime, batch: int) -> int:
    projected = exists().where(
        and_(
            Notification.user_id == RewardLedgerEntry.user_id,
            Notification.source_type == "REWARD_ENTRY",
            Notification.source_ref == cast(RewardLedgerEntry.id, String),
        )
    )
    rows = (
        await session.execute(
            select(
                RewardLedgerEntry.id,
                RewardLedgerEntry.user_id,
                RewardLedgerEntry.entry_type,
                RewardLedgerEntry.status,
                RewardLedgerEntry.amount_paise,
            )
            .where(RewardLedgerEntry.created_at >= since, ~projected)
            .order_by(RewardLedgerEntry.created_at, RewardLedgerEntry.id)
            .limit(batch)
        )
    ).all()
    created = 0
    for row in rows:
        template = _REWARD_TEMPLATES.get(row.entry_type, "REWARD_ADJUSTED")
        # The recipient's own ledger amount (never the other party's, never remaining capacity).
        amount = row.amount_paise if template in AMOUNT_TEMPLATES else None
        if await insert_notification(
            session,
            planned=Planned(row.user_id, template, amount_paise=amount),
            source_type="REWARD_ENTRY",
            source_ref=str(row.id),
        ):
            created += 1
    return created


async def project_pending(db: Database, *, batch: int = DEFAULT_BATCH) -> int:
    """One projection pass. Idempotent and safe to run from several workers at once."""
    async with db.transaction() as session:
        since = await _watermark(session)
        if since is None:
            logger.error("notifier_watermark_missing")
            return 0
        created = await _project_outbox(session, since, batch)
        created += await _project_behaviour(session, since, batch)
        created += await _project_rewards(session, since, batch)
    return created
