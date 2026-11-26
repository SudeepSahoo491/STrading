"""The P6 worker jobs: order expiry, evidence acceptance, seller-evidence timers and automatic
verification (PDF §15–§18, §56; owner decisions D-055, D-056, D-059, D-060).

Each unit of work runs in its **own transaction** with the order row locked; every job is
idempotent and safe to run concurrently with itself and with the API (row locks, ``SKIP
LOCKED`` batches, unique constraints). A local polling worker runs them until Cloud Tasks and
Cloud Scheduler arrive (D-014, P12); tests call them directly.

* ``expire_orders``: an ``AWAITING_BUYER_EVIDENCE`` order past its 29-minute lock becomes
  ``EXPIRED``; the listing is released and the settlement ends ``REJECTED`` (D-056, D-061).
* ``accept_evidence``: a submission whose screenshot finished the media pipeline is accepted
  only if it is clean **and**, for the buyer, the order is still inside its 29-minute window
  (the whole buyer process counts, D-056). Accepting the buyer's evidence moves the order to
  ``AWAITING_SELLER_EVIDENCE``, starts the seller's clock and pins the listing hold so it never
  lapses (D-055 item d). Accepting the seller's evidence moves it to ``VERIFYING``.
* ``seller_timer_steps``: 12 h freeze of the settlement and -2, 48 h -2, every further 24 h -2
  (PDF §17), floor 4 and a red-flag case at 4 (D-062 item 5). A step is skipped when the seller
  had submitted evidence before it was due and that evidence was accepted; it waits while such
  evidence is still being checked. Steps stop once the seller's evidence is accepted or staff
  end the order (D-059). When the late window (16 h to 64 h, D-119) ends without seller
  evidence, a review case opens once for SUPER_ADMIN.
* ``run_verifications``: every ``VERIFYING`` order runs the ``TransactionVerificationService``.
* P7: no commission job: a referral commission is credited in the finalization transaction
  itself (owner, D-080 item 5). The first-1000 bonus has no job either: it is granted in the
  consent transaction that completes registration (owner correction, D-075).
* P8: ``fraud.listing_checks.run_listing_checks`` records the behaviour, fraud-risk and
  blocking-case checks of listings awaiting them (D-076 item 5). The seller-timer steps now
  restrict the account at the 4.0 floor (D-076 item 3).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from strading.audit.writer import Actor, record_audit
from strading.behaviour.points import apply_step
from strading.core.request_context import correlation_scope
from strading.db.engine import Database
from strading.db.models.evidence import (
    EvidenceFile,
    PaymentEvidenceSubmission,
    PaymentVerificationEvent,
    TransactionVerificationRecord,
)
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.orders import Order
from strading.db.models.products import Upload
from strading.fraud import listing_checks
from strading.fraud.conduct import conduct_pass
from strading.listings import lifecycle
from strading.listings.policies import LIFETIME_KEY, ListingLifetime
from strading.ops.outbox import enqueue_event
from strading.orders.evidence import verification_event
from strading.orders.policies import (
    BEHAVIOUR_RULES_KEY,
    SELLER_TIMEOUTS_KEY,
    BehaviourRules,
    SellerTimeoutPolicy,
    required,
)
from strading.orders.service import release_listing
from strading.orders.transitions import freeze_settlement, lock_order, move_order
from strading.payments.verification import (
    REVIEW_REQUESTED,
    SELLER_WINDOW_CLOSED,
    TransactionVerificationService,
    open_review_case,
    request_review,
    verification_held,
)
from strading.products.retire import product_deleted_with, retire_expired_drafts

logger = logging.getLogger(__name__)

ACTOR: Final = Actor.system("order-jobs")
BATCH: Final = 50


async def _db_now(session: AsyncSession) -> datetime:
    now: datetime = (await session.execute(select(func.now()))).scalar_one()
    return now


# ---- expiry (D-056) ------------------------------------------------------------------------
async def expire_orders(db: Database) -> int:
    async with db.transaction() as session:
        due = list(
            (
                await session.execute(
                    select(Order.id)
                    .where(
                        Order.status == "AWAITING_BUYER_EVIDENCE",
                        Order.lock_expires_at <= func.now(),
                    )
                    .order_by(Order.lock_expires_at)
                    .limit(BATCH)
                )
            ).scalars()
        )
    expired = 0
    for order_id in due:
        async with db.transaction() as session:
            order = await lock_order(session, order_id)
            now = await _db_now(session)
            if order.status != "AWAITING_BUYER_EVIDENCE" or order.lock_expires_at > now:
                continue
            await move_order(
                session,
                order,
                "EXPIRED",
                actor=ACTOR,
                reason="BUYER_EVIDENCE_WINDOW_ENDED",
                values={"expired_at": func.now()},
            )
            await release_listing(session, order, reason="ORDER_EXPIRED", actor=ACTOR)
            await _reject_pending(session, order.id, "BUYER", "WINDOW_CLOSED")
            expired += 1
    return expired


async def _reject_pending(
    session: AsyncSession, order_id: uuid.UUID, role: str, reason: str
) -> None:
    await session.execute(
        update(PaymentEvidenceSubmission)
        .where(
            PaymentEvidenceSubmission.order_id == order_id,
            PaymentEvidenceSubmission.role == role,
            PaymentEvidenceSubmission.status == "SUBMITTED",
        )
        .values(status="REJECTED", rejection_reason=reason, decided_at=func.now())
    )


# ---- evidence acceptance (D-055 item a, D-056) ------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Pending:
    submission_id: uuid.UUID
    order_id: uuid.UUID


async def accept_evidence(db: Database) -> int:
    async with db.transaction() as session:
        pending = [
            _Pending(row.id, row.order_id)
            for row in (
                await session.execute(
                    select(PaymentEvidenceSubmission.id, PaymentEvidenceSubmission.order_id)
                    .join(Upload, Upload.id == PaymentEvidenceSubmission.upload_id)
                    .where(
                        PaymentEvidenceSubmission.status == "SUBMITTED",
                        Upload.status != "ISSUED",
                    )
                    .order_by(PaymentEvidenceSubmission.created_at)
                    .limit(BATCH)
                )
            ).all()
        ]
    decided = 0
    for item in pending:
        async with db.transaction() as session:
            if await _decide(session, item):
                decided += 1
    return decided


async def _decide(session: AsyncSession, item: _Pending) -> bool:
    order = await lock_order(session, item.order_id)
    submission = (
        await session.execute(
            select(PaymentEvidenceSubmission)
            .where(PaymentEvidenceSubmission.id == item.submission_id)
            .with_for_update()
        )
    ).scalar_one()
    if submission.status != "SUBMITTED":
        return False
    upload = (
        await session.execute(
            select(Upload.status, Upload.rejection_reason).where(Upload.id == submission.upload_id)
        )
    ).one()
    clean_file = (
        await session.execute(
            select(EvidenceFile.id).where(
                EvidenceFile.upload_id == submission.upload_id, EvidenceFile.status == "CLEAN"
            )
        )
    ).scalar_one_or_none()
    now = await _db_now(session)
    role = submission.role
    status_column = "buyer_evidence_status" if role == "BUYER" else "seller_evidence_status"
    reason: str | None = None
    if upload.status != "CLEAN" or clean_file is None:
        reason = upload.rejection_reason or "PROCESSING_FAILED"
    elif role == "BUYER" and (
        order.status != "AWAITING_BUYER_EVIDENCE" or order.buyer_evidence_status != "SUBMITTED"
    ):
        reason = "ORDER_CLOSED"
    elif role == "BUYER" and now >= order.lock_expires_at:
        reason = "WINDOW_CLOSED"  # D-056: acceptance must happen inside the 29 minutes
    elif role == "SELLER" and not (
        order.seller_evidence_status == "SUBMITTED"
        and (
            order.status == "AWAITING_SELLER_EVIDENCE"
            or (order.status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE")
        )
    ):
        reason = "ORDER_CLOSED"
    if reason is not None:
        await session.execute(
            update(PaymentEvidenceSubmission)
            .where(PaymentEvidenceSubmission.id == submission.id)
            .values(status="REJECTED", rejection_reason=reason[:32], decided_at=func.now())
        )
        if getattr(order, status_column) == "SUBMITTED" and order.status not in {
            "COMPLETED",
            "REJECTED",
            "EXPIRED",
            "CANCELLED",
        }:
            await session.execute(
                update(Order)
                .where(Order.id == order.id)
                .values({status_column: "REJECTED", "updated_at": func.now()})
            )
        await verification_event(
            session,
            order.id,
            "EVIDENCE_REJECTED",
            actor=ACTOR.actor_id or "system",
            detail={"role": role, "reason": reason},
        )
        await record_audit(
            session,
            actor=ACTOR,
            action="payment_evidence.rejected",
            resource_type="order",
            resource_id=order.public_id,
            after={"role": role, "reason": reason},
        )
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="payment_evidence.rejected",
            payload={"order_id": order.public_id, "role": role, "reason": reason},
        )
        return True
    await session.execute(
        update(PaymentEvidenceSubmission)
        .where(PaymentEvidenceSubmission.id == submission.id)
        .values(status="ACCEPTED", decided_at=func.now())
    )
    if role == "BUYER":
        await session.execute(
            update(Order)
            .where(Order.id == order.id)
            .values(
                buyer_evidence_status="ACCEPTED",
                buyer_evidence_accepted_at=now,
                seller_evidence_clock_started_at=now,  # D-056: the seller's T+0
                updated_at=func.now(),
            )
        )
        set_committed_value(order, "buyer_evidence_status", "ACCEPTED")
        await move_order(
            session,
            order,
            "AWAITING_SELLER_EVIDENCE",
            actor=ACTOR,
            reason="BUYER_EVIDENCE_ACCEPTED",
        )
        await lifecycle.pin_hold(
            session, listing_id=order.listing_id, hold_token=order.hold_token, actor=ACTOR
        )
    else:
        await session.execute(
            update(Order)
            .where(Order.id == order.id)
            .values(
                seller_evidence_status="ACCEPTED",
                seller_evidence_accepted_at=now,
                updated_at=func.now(),
            )
        )
        set_committed_value(order, "seller_evidence_status", "ACCEPTED")
        if order.status == "AWAITING_SELLER_EVIDENCE":
            await move_order(
                session, order, "VERIFYING", actor=ACTOR, reason="SELLER_EVIDENCE_ACCEPTED"
            )
    await verification_event(
        session,
        order.id,
        "EVIDENCE_ACCEPTED",
        actor=ACTOR.actor_id or "system",
        detail={"role": role, "version_no": submission.version_no},
    )
    await record_audit(
        session,
        actor=ACTOR,
        action="payment_evidence.accepted",
        resource_type="order",
        resource_id=order.public_id,
        after={"role": role, "version_no": submission.version_no},
    )
    return True


# ---- seller evidence timers (§17, §21A; D-056, D-062 item 5) ---------------------------------
async def seller_timer_steps(db: Database) -> int:
    async with db.transaction() as session:
        candidates = list(
            (
                await session.execute(
                    select(Order.id)
                    .where(
                        Order.seller_evidence_clock_started_at.is_not(None),
                        Order.seller_evidence_status != "ACCEPTED",
                        (Order.status == "AWAITING_SELLER_EVIDENCE")
                        | (
                            (Order.status == "FROZEN")
                            & (Order.frozen_from_status == "AWAITING_SELLER_EVIDENCE")
                        ),
                    )
                    .order_by(Order.seller_evidence_clock_started_at)
                    .limit(BATCH)
                )
            ).scalars()
        )
    applied = 0
    for order_id in candidates:
        async with db.transaction() as session:
            applied += await _timer_steps_for(session, order_id)
    return applied


async def _timer_steps_for(session: AsyncSession, order_id: uuid.UUID) -> int:
    order = await lock_order(session, order_id)
    if order.seller_evidence_clock_started_at is None or order.seller_evidence_status == "ACCEPTED":
        return 0
    if not (
        order.status == "AWAITING_SELLER_EVIDENCE"
        or (order.status == "FROZEN" and order.frozen_from_status == "AWAITING_SELLER_EVIDENCE")
    ):
        return 0
    timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
    rules = await required(session, BEHAVIOUR_RULES_KEY, BehaviourRules)
    now = await _db_now(session)
    clock = order.seller_evidence_clock_started_at
    elapsed_hours = int((now - clock).total_seconds() // 3600)
    seller = (
        await session.execute(select(User.public_id).where(User.id == order.seller_user_id))
    ).scalar_one()
    submissions = (
        await session.execute(
            select(PaymentEvidenceSubmission.status, PaymentEvidenceSubmission.created_at).where(
                PaymentEvidenceSubmission.order_id == order.id,
                PaymentEvidenceSubmission.role == "SELLER",
            )
        )
    ).all()
    applied = 0
    for rule_code, step_no, at_hours, change in timeouts.value.due_steps(elapsed_hours):
        due_at = clock + timedelta(hours=at_hours)
        before_due = [s for s in submissions if s.created_at < due_at]
        if any(s.status == "SUBMITTED" for s in before_due):
            break  # evidence submitted in time is still being checked: decide later
        if any(s.status == "ACCEPTED" for s in before_due):
            break  # resolved before this step was due
        deduction = await apply_step(
            session,
            user_id=order.seller_user_id,
            user_public_id=seller,
            order_id=order.id,
            order_public_id=order.public_id,
            rule_code=rule_code,
            step_no=step_no,
            change_tenths=change,
            rules=rules.value,
            actor=ACTOR,
        )
        if deduction is None:
            continue
        applied += 1
        if at_hours == timeouts.value.freeze_after_hours:
            await freeze_settlement(session, order.id, actor=ACTOR, reason="SELLER_EVIDENCE_12H")
        await enqueue_event(
            session,
            aggregate_type="order",
            aggregate_id=order.public_id,
            event_type="seller.evidence_overdue",
            payload={
                "order_id": order.public_id,
                "rule_code": rule_code,
                "step_no": step_no,
                "points_tenths": deduction.points_after,
            },
        )
    window = timeouts.value.seller_window(clock, now)
    if window.state == "CLOSED" and order.seller_evidence_status != "SUBMITTED":
        await _late_window_closed(session, order)
    return applied


async def _late_window_closed(session: AsyncSession, order: Order) -> None:
    """The late window ended without seller evidence (owner, D-119): a review case opens once,
    so SUPER_ADMIN resolves the order. The order itself stays where it is; the penalty steps
    continue as before."""
    done = await session.execute(
        select(PaymentVerificationEvent.id).where(
            PaymentVerificationEvent.order_id == order.id,
            PaymentVerificationEvent.event_type == SELLER_WINDOW_CLOSED,
        )
    )
    if done.first() is not None:
        return
    case_public_id = await open_review_case(
        session, order, reasons=[SELLER_WINDOW_CLOSED], priority=60
    )
    await verification_event(
        session, order.id, SELLER_WINDOW_CLOSED, actor=ACTOR.actor_id or "system"
    )
    await record_audit(
        session,
        actor=ACTOR,
        action="payment.review_opened_automatically",
        resource_type="order",
        resource_id=order.public_id,
        after={"case_id": case_public_id, "kind": SELLER_WINDOW_CLOSED},
    )
    await enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id=order.public_id,
        event_type="seller.late_window_closed",
        payload={"order_id": order.public_id, "case_id": case_public_id},
    )


# ---- verification (D-060) ---------------------------------------------------------------------
async def run_verifications(db: Database) -> dict[str, int]:
    async with db.transaction() as session:
        due = list(
            (
                await session.execute(
                    select(Order.id)
                    .where(
                        Order.status == "VERIFYING",
                        # D-068: verified once; a held order waits for a help request.
                        ~exists().where(TransactionVerificationRecord.order_id == Order.id),
                    )
                    .order_by(Order.updated_at)
                    .limit(BATCH)
                )
            ).scalars()
        )
    outcomes: dict[str, int] = {}
    service = TransactionVerificationService()
    for order_id in due:
        async with db.transaction() as session:
            outcome = await service.verify_order(session, order_id, await _db_now(session))
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return outcomes


async def open_requested_reviews(db: Database) -> int:
    """Open staff review for held orders whose buyer or seller asked for help (owner, D-068):
    a ``REVIEW_REQUESTED`` event recorded after the order's latest verification."""
    latest = (
        select(func.max(TransactionVerificationRecord.created_at))
        .where(TransactionVerificationRecord.order_id == Order.id)
        .scalar_subquery()
    )
    async with db.transaction() as session:
        due = list(
            (
                await session.execute(
                    select(Order.id)
                    .where(
                        Order.status == "VERIFYING",
                        exists().where(
                            PaymentVerificationEvent.order_id == Order.id,
                            PaymentVerificationEvent.event_type == REVIEW_REQUESTED,
                            PaymentVerificationEvent.created_at >= latest,
                        ),
                    )
                    .order_by(Order.updated_at)
                    .limit(BATCH)
                )
            ).scalars()
        )
    opened = 0
    for order_id in due:
        async with db.transaction() as session:
            order = await lock_order(session, order_id)
            if not await verification_held(session, order):
                continue
            requested_by: str | None = (
                await session.execute(
                    select(PaymentVerificationEvent.detail["requested_by"].astext)
                    .where(
                        PaymentVerificationEvent.order_id == order_id,
                        PaymentVerificationEvent.event_type == REVIEW_REQUESTED,
                    )
                    .order_by(PaymentVerificationEvent.created_at.desc())
                    .limit(1)
                )
            ).scalar_one()
            await request_review(
                session, order, requested_by=requested_by or "PARTY", actor=ACTOR, note=None
            )
            opened += 1
    return opened


async def tidy_holds(db: Database) -> int:
    async with db.transaction() as session:
        return await lifecycle.expire_holds(session, actor=ACTOR)


async def run_once(db: Database) -> dict[str, object]:
    """One pass of every job, in dependency order. Returns counts for logs and tests."""
    with correlation_scope():
        return {
            "expired": await expire_orders(db),
            "evidence_decided": await accept_evidence(db),
            "timer_steps": await seller_timer_steps(db),
            "verifications": await run_verifications(db),
            # D-068: only after an explicit help request.
            "reviews_opened": await open_requested_reviews(db),
            # P8: the behaviour, fraud-risk and blocking-case checks of new listings (D-076).
            "listing_checks": await listing_checks.run_listing_checks(db),
            # D-122 item 2: unsold listings end after their time for sale.
            "listings_ended": await end_unsold_listings(db),
            # D-156: unfinished drafts are deleted; seller conduct review cases.
            "drafts_retired": await retire_expired_drafts(db),
            **await conduct_pass(db),
        }


def _for_sale_since() -> Any:
    """When the listing's current time for sale began (D-155): publication, or the last time a
    buyer's hold was released. Listings published before migration 0035 fall back to
    ``published_at``."""
    return func.coalesce(Listing.for_sale_since, Listing.published_at)


async def end_unsold_listings(db: Database) -> int:
    """End the published listings whose time for sale has run out; their reserved capacity
    returns to the seller (D-122 item 2; one hour since D-155, restarting after a released
    hold)."""
    async with db.transaction() as session:
        lifetime = await required(session, LIFETIME_KEY, ListingLifetime)
        cutoff = await _db_now(session) - timedelta(hours=lifetime.value.for_sale_hours)
        candidates = list(
            (
                await session.execute(
                    select(Listing.id, Listing.public_id)
                    .where(Listing.status == "PUBLISHED", _for_sale_since() <= cutoff)
                    .order_by(_for_sale_since())
                    .limit(BATCH)
                )
            ).all()
        )
    ended = 0
    for listing_id, public in candidates:
        async with db.transaction() as session:
            if await lifecycle.end_unsold(session, listing_id=listing_id, actor=ACTOR):
                await enqueue_event(
                    session,
                    aggregate_type="listing",
                    aggregate_id=public,
                    event_type="listing.ended_unsold",
                    payload={
                        "listing_id": public,
                        "product_deleted": await product_deleted_with(session, listing_id),
                    },
                )
                await record_audit(
                    session,
                    actor=ACTOR,
                    action="listing.ended_unsold",
                    resource_type="listing",
                    resource_id=public,
                    after={"for_sale_hours": lifetime.value.for_sale_hours},
                )
                ended += 1
    return ended
