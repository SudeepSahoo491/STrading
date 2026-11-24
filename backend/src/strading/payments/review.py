"""PaymentReviewCaseService: the staff decisions on the payment-review queue (PDF §15, §18,
§21A, §56; owner decisions D-055, D-058 item d, D-059, D-060, D-062 item 4).

Service-layer use cases only: the staff-facing admin endpoint is P10 (D-058 item f), which
will build the ``StaffPrincipal`` and require step-up for these actions. They run on the admin
database role and never trust anything a consumer sends.

* **Approve** (FINANCE, ADMIN, SUPER_ADMIN; D-062 item 4): staff record the amount actually
  received; the same §56 finalization runs. An underpayment is never approved (D-058 item e).
  Staff may approve an overpayment; the excess is recorded, never added or deducted
  automatically; a correction is a manual admin adjustment on request (owner, D-066).
* **Reject** (the same roles): ``REJECTED``; the listing is released (D-055 item c); the
  settlement ends ``REJECTED``. False-UTR incidents and penalties are P8 (Q-011).
* **Request additional evidence** (also SUPPORT_AGENT): the order stays ``UNDER_REVIEW``; the
  requested party sends stronger evidence through the review case (§15).
* **Cancel** (the approve roles): staff end an unresolved order, e.g. ``SELLER_EVIDENCE_MISSING``
  (D-059 item c). It never counts against or penalizes the buyer; refunds are P9.
* **Freeze / unfreeze** (the approve roles): an admin or fraud hold (D-055). Unfreezing returns
  the order to where it was; a frozen settlement stays frozen (D-056 item d, D-061 item d).
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.evidence import (
    PaymentEvidenceSubmission,
    PaymentReviewCase,
    PaymentVerificationEvent,
    TransactionVerificationRecord,
)
from strading.db.models.orders import Order, OrderCancellation
from strading.listings.capacity import CapacityError
from strading.ops.outbox import enqueue_event
from strading.orders.evidence import verification_event
from strading.orders.service import release_listing
from strading.orders.state import FREEZABLE, OPEN
from strading.orders.transitions import lock_order, move_order
from strading.payments.finalization import (
    FinalizationBlockedError,
    FinalizationOutcome,
    FinalizationRequest,
    finalize,
)
from strading.payments.verification import (
    SELLER_WINDOW_CLOSED,
    open_review_case,
    request_review,
)

# D-062 item 4 (Q-038): who may decide; support agents may only request evidence.
DECISION_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
EVIDENCE_REQUEST_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
StaffCancelReason = Literal["SELLER_EVIDENCE_MISSING", "STAFF_DECISION"]


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 500:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    return cleaned


async def _order(session: AsyncSession, order_public_id: str) -> Order:
    try:
        public_id = normalize_public_id(order_public_id, expected_prefix="ORD")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    order_id = (
        await session.execute(select(Order.id).where(Order.public_id == public_id))
    ).scalar_one_or_none()
    if order_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return await lock_order(session, order_id)


async def _close_case(session: AsyncSession, order_id: uuid.UUID, status: str, reason: str) -> None:
    await session.execute(
        update(PaymentReviewCase)
        .where(
            PaymentReviewCase.order_id == order_id,
            PaymentReviewCase.status.in_(("OPEN", "AWAITING_EVIDENCE")),
        )
        .values(status=status, closed_at=func.now(), decision_reason=reason[:500])
    )


async def _seller_window_closed_without_evidence(session: AsyncSession, order: Order) -> bool:
    """D-153 (owner): the seller's late window closed (D-119) and the seller never sent evidence
    that was accepted, while the order still waits for it."""
    if order.status != "AWAITING_SELLER_EVIDENCE":
        return False
    closed = await session.execute(
        select(PaymentVerificationEvent.id).where(
            PaymentVerificationEvent.order_id == order.id,
            PaymentVerificationEvent.event_type == SELLER_WINDOW_CLOSED,
        )
    )
    if closed.first() is None:
        return False
    seller = await session.execute(
        select(PaymentEvidenceSubmission.id).where(
            PaymentEvidenceSubmission.order_id == order.id,
            PaymentEvidenceSubmission.role == "SELLER",
            PaymentEvidenceSubmission.status == "ACCEPTED",
        )
    )
    return seller.first() is None


async def _bring_closed_window_to_review(
    session: AsyncSession, order: Order, staff: StaffPrincipal
) -> bool:
    """D-153: SUPER_ADMIN decides an order whose seller window closed without evidence. The order
    moves through the D-055 table (``VERIFYING`` then ``UNDER_REVIEW``; the frozen settlement
    stays frozen) so the usual decisions apply. Returns whether it did."""
    if not await _seller_window_closed_without_evidence(session, order):
        return False
    for target in ("VERIFYING", "UNDER_REVIEW"):
        await move_order(session, order, target, actor=staff.actor, reason="SELLER_WINDOW_CLOSED")
        await session.refresh(order)
    return True


async def approve_payment(
    session: AsyncSession,
    principal: object,
    *,
    order_public_id: str,
    amount_received_paise: int,
    reason: str,
) -> FinalizationOutcome:
    staff: StaffPrincipal = require_staff_role(principal, DECISION_ROLES)
    reason = _reason(reason)
    order = await _order(session, order_public_id)
    # D-153 (owner, amends D-059): after the seller's window closed without evidence, SUPER_ADMIN
    # may still complete the order; the seller then gets no sale reward and no recovery.
    waived = await _bring_closed_window_to_review(session, order, staff)
    if order.status != "UNDER_REVIEW":
        if order.status == "FROZEN":
            raise AppError(ErrorCode.CONFLICT_STATE, "Unfreeze the order before approving it.")
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "This order can be approved only when it is under review or after the seller's "
            "evidence window has closed.",
        )
    if amount_received_paise < order.amount_paise:
        # D-058 item e: an underpayment is never verified; request evidence or reject.
        raise AppError(
            ErrorCode.CONFLICT_STATE, "An amount below the order amount can never be approved."
        )
    try:
        async with session.begin_nested():
            outcome = await finalize(
                session,
                order,
                FinalizationRequest(
                    verified_by="STAFF",
                    actor=staff.actor,
                    amount_received_paise=amount_received_paise,
                    staff_id=staff.staff_id,
                    adapter="MANUAL_REVIEW",
                    seller_evidence_waived=waived,
                ),
            )
    except FinalizationBlockedError as blocked:
        raise AppError(
            ErrorCode.CONFLICT_STATE, f"This order cannot be completed ({blocked.reason})."
        ) from None
    except CapacityError:
        raise AppError(ErrorCode.CONFLICT_STATE, "The listing cannot be completed.") from None
    await record_audit(
        session,
        actor=staff.actor,
        action="payment.approved_by_staff",
        resource_type="order",
        resource_id=order.public_id,
        after={"amount_received_paise": amount_received_paise, "seller_evidence_waived": waived},
        reason=reason,
    )
    return outcome


async def reject_payment(
    session: AsyncSession, principal: object, *, order_public_id: str, reason: str
) -> None:
    staff: StaffPrincipal = require_staff_role(principal, DECISION_ROLES)
    reason = _reason(reason)
    order = await _order(session, order_public_id)
    await _bring_closed_window_to_review(session, order, staff)  # D-153
    if order.status not in {"UNDER_REVIEW", "FROZEN"}:
        raise AppError(ErrorCode.CONFLICT_STATE, "Only an order under review can be rejected.")
    await session.execute(
        pg_insert(TransactionVerificationRecord).values(
            id=uuid7(),
            order_id=order.id,
            adapter="MANUAL_REVIEW",
            result="REJECTED",
            decided_by_staff_id=staff.staff_id,
            review_reasons=["STAFF_REJECTED"],
        )
    )
    await move_order(
        session,
        order,
        "REJECTED",
        actor=staff.actor,
        reason="STAFF_REJECTED",
        values={"rejected_at": func.now()},
    )
    await release_listing(session, order, reason="ORDER_REJECTED", actor=staff.actor)
    await _close_case(session, order.id, "RESOLVED_REJECTED", reason)
    await verification_event(session, order.id, "STAFF_REJECTED", actor=staff.staff_id)
    await record_audit(
        session,
        actor=staff.actor,
        action="payment.rejected_by_staff",
        resource_type="order",
        resource_id=order.public_id,
        reason=reason,
    )


async def open_review_on_request(
    session: AsyncSession, principal: object, *, order_public_id: str, reason: str
) -> str:
    """Staff open review of a held order because a customer asked for help (for example
    through customer care), owner D-068. SUPPORT_AGENT may do this; deciding stays with
    DECISION_ROLES. A mismatch alone never opens review."""
    staff: StaffPrincipal = require_staff_role(principal, EVIDENCE_REQUEST_ROLES)
    reason = _reason(reason)
    order = await _order(session, order_public_id)
    return await request_review(
        session, order, requested_by="STAFF", actor=staff.actor, note=reason
    )


async def request_additional_evidence(
    session: AsyncSession,
    principal: object,
    *,
    order_public_id: str,
    party: Literal["BUYER", "SELLER"],
    note: str,
) -> str:
    staff: StaffPrincipal = require_staff_role(principal, EVIDENCE_REQUEST_ROLES)
    note = _reason(note)
    if party not in {"BUYER", "SELLER"}:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    order = await _order(session, order_public_id)
    if order.status not in OPEN:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order is closed.")
    case_public_id = await open_review_case(
        session, order, reasons=["ADDITIONAL_EVIDENCE_REQUESTED"], priority=50
    )
    await session.execute(
        update(PaymentReviewCase)
        .where(PaymentReviewCase.public_id == case_public_id)
        .values(
            status="AWAITING_EVIDENCE",
            requested_party=party,
            request_note=note,
            assigned_staff_id=staff.staff_id,
        )
    )
    await verification_event(
        session,
        order.id,
        "ADDITIONAL_EVIDENCE_REQUESTED",
        actor=staff.staff_id,
        detail={"party": party},
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="payment.additional_evidence_requested",
        resource_type="order",
        resource_id=order.public_id,
        after={"party": party, "case_id": case_public_id},
        reason=note,
    )
    await enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id=order.public_id,
        event_type="payment.additional_evidence_requested",
        payload={"order_id": order.public_id, "case_id": case_public_id, "party": party},
    )
    return case_public_id


async def cancel_order(
    session: AsyncSession,
    principal: object,
    *,
    order_public_id: str,
    reason_code: StaffCancelReason,
    reason: str,
) -> None:
    staff: StaffPrincipal = require_staff_role(principal, DECISION_ROLES)
    reason = _reason(reason)
    if reason_code not in {"SELLER_EVIDENCE_MISSING", "STAFF_DECISION"}:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    order = await _order(session, order_public_id)
    if order.status not in OPEN:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order is closed.")
    # D-059 item c: a staff cancellation never counts against or penalizes the buyer.
    await session.execute(
        pg_insert(OrderCancellation).values(
            id=uuid7(),
            order_id=order.id,
            buyer_user_id=order.buyer_user_id,
            actor_type="STAFF",
            staff_id=staff.staff_id,
            reason_code=reason_code,
            reason_text=reason,
        )
    )
    await move_order(
        session,
        order,
        "CANCELLED",
        actor=staff.actor,
        reason=f"STAFF_{reason_code}",
        values={"cancelled_at": func.now()},
    )
    await release_listing(session, order, reason="ORDER_CANCELLED_BY_STAFF", actor=staff.actor)
    await _close_case(session, order.id, "CLOSED_CANCELLED", reason)
    await verification_event(
        session, order.id, "STAFF_CANCELLED", actor=staff.staff_id, detail={"reason": reason_code}
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="order.cancelled_by_staff",
        resource_type="order",
        resource_id=order.public_id,
        after={"reason_code": reason_code},
        reason=reason,
    )


async def freeze_order(
    session: AsyncSession, principal: object, *, order_public_id: str, reason: str
) -> None:
    staff: StaffPrincipal = require_staff_role(principal, DECISION_ROLES)
    reason = _reason(reason)
    order = await _order(session, order_public_id)
    if order.status not in FREEZABLE:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order cannot be frozen.")
    await move_order(session, order, "FROZEN", actor=staff.actor, reason="STAFF_FREEZE")
    await record_audit(
        session,
        actor=staff.actor,
        action="order.frozen",
        resource_type="order",
        resource_id=order.public_id,
        reason=reason,
    )


async def unfreeze_order(
    session: AsyncSession, principal: object, *, order_public_id: str, reason: str
) -> str:
    staff: StaffPrincipal = require_staff_role(principal, DECISION_ROLES)
    reason = _reason(reason)
    order = await _order(session, order_public_id)
    if order.status != "FROZEN" or order.frozen_from_status is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order is not frozen.")
    back = order.frozen_from_status
    # The settlement does not follow: a frozen settlement stays frozen (D-061 item d).
    await move_order(
        session, order, back, actor=staff.actor, reason="STAFF_UNFREEZE", mirror_settlement=False
    )
    if back == "AWAITING_SELLER_EVIDENCE" and order.seller_evidence_status == "ACCEPTED":
        # The seller's evidence arrived while frozen: verification can start now.
        await move_order(
            session, order, "VERIFYING", actor=staff.actor, reason="SELLER_EVIDENCE_ACCEPTED"
        )
    await record_audit(
        session,
        actor=staff.actor,
        action="order.unfrozen",
        resource_type="order",
        resource_id=order.public_id,
        after={"status": order.status},
        reason=reason,
    )
    return order.status
