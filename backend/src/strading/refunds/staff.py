"""Staff use cases of the manual refund flow (PDF §38, §64; owner decisions Q-014 via D-078;
engineering specifics D-079). Service layer with no endpoint (the admin API is P10); admin
database role. STrading never moves refund money.

Flow (owner D-078):

1. ``open_case``: the buyer contacted Customer Care with proof (their ticket); staff open a
   refund case for the order. Nothing changes automatically.
2. ``place_hold``: the seller-side amount is put on hold (released or applied later).
3. ``instruct_seller``: staff set the refund amount (partial allowed) and send the seller a
   read-only refund instruction alert: refund the buyer through the original bank/UPI route and
   upload evidence.
4. The seller uploads refund evidence (consumer API).
5. ``verify_evidence``: staff accept it (``REFUND_VERIFIED``) or reject it (the seller is asked
   again).
6. ``record_seller_default``: if the seller does not refund, staff record the refund amount as
   the seller's obligation on the separate obligation ledger (``SELLER_DEFAULTED``).
7. ``complete``: staff choose which reversals apply (``refunds.reversals``); each is a separate
   audited adjustment, applied only now; the hold is applied; the case is ``RESOLVED``.
``reject`` closes an open case without a refund and releases the hold.

SUPER_ADMIN performs every step directly; there is no second-approval threshold (owner, D-080
items 1 and 2). Every step is a ``refund_case_events`` row and an audit entry.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.adjustments.ledger import record_adjustment
from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.core.envelope import money_out
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.evidence import Payment, PaymentEvidenceSubmission
from strading.db.models.identity import User
from strading.db.models.orders import Order
from strading.db.models.products import Upload
from strading.db.models.refunds import (
    RefundCase,
    RefundCaseEvent,
    RefundEvidence,
    RefundObligationEntry,
    SellerHold,
)
from strading.db.models.rewards import Settlement
from strading.db.models.support import SupportTicket
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.notifications import staff as notices
from strading.ops.outbox import enqueue_event
from strading.refunds import reversals
from strading.refunds.reversals import Reversal
from strading.support.uploads import public_id

REFUND_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
REFUNDABLE_ORDER_STATUSES: Final = frozenset({"COMPLETED", "REJECTED", "CANCELLED"})


@dataclass(frozen=True, slots=True)
class RefundOutcome:
    refund_status: str
    adjustments: tuple[str, ...] = ()


def _reason(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


def _amount(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An amount must be a positive number of paise.")
    return value


async def _event(
    session: AsyncSession,
    case: RefundCase,
    code: str,
    *,
    to_status: str,
    staff: StaffPrincipal,
    detail: dict[str, Any] | None = None,
) -> None:
    await session.execute(
        pg_insert(RefundCaseEvent).values(
            id=uuid7(),
            refund_case_id=case.id,
            event_code=code,
            from_status=case.status,
            to_status=to_status,
            actor_type="ADMIN",
            actor_id=staff.staff_id,
            detail=detail or {},
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action=f"refund.{code.lower()}",
        resource_type="refund_case",
        resource_id=case.public_id,
        before={"status": case.status},
        after={"status": to_status, **(detail or {})},
    )


async def _move(session: AsyncSession, case: RefundCase, status: str, **values: Any) -> None:
    await session.execute(
        update(RefundCase)
        .where(RefundCase.id == case.id)
        .values(status=status, updated_at=func.now(), **values)
    )


async def _case(session: AsyncSession, refund_public_id: str) -> RefundCase:
    case = (
        await session.execute(
            select(RefundCase)
            .where(RefundCase.public_id == public_id(refund_public_id, "RFD"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return case


async def _active_hold(session: AsyncSession, case: RefundCase) -> SellerHold | None:
    return (
        await session.execute(
            select(SellerHold)
            .where(SellerHold.refund_case_id == case.id, SellerHold.status == "ACTIVE")
            .with_for_update()
        )
    ).scalar_one_or_none()


async def _end_hold(
    session: AsyncSession, case: RefundCase, staff: StaffPrincipal, status: str, reason: str
) -> None:
    hold = await _active_hold(session, case)
    if hold is None:
        return
    await session.execute(
        update(SellerHold)
        .where(SellerHold.id == hold.id)
        .values(status=status, ended_by=staff.staff_id, end_reason=reason, ended_at=func.now())
    )
    code = "HOLD_APPLIED" if status == "APPLIED" else "HOLD_RELEASED"
    await _event(
        session, case, code, to_status=case.status, staff=staff, detail={"hold": hold.public_id}
    )


async def _cap(session: AsyncSession, order: Order) -> int:
    """The most a refund may reach: the order amount, the recorded amount received, or the
    buyer's accepted evidence amount, whichever is highest (a safety bound, never a value)."""
    received = (
        await session.execute(
            select(Payment.amount_received_paise).where(Payment.order_id == order.id)
        )
    ).scalar_one_or_none()
    claimed = (
        await session.execute(
            select(func.max(PaymentEvidenceSubmission.amount_claimed_paise)).where(
                PaymentEvidenceSubmission.order_id == order.id,
                PaymentEvidenceSubmission.role == "BUYER",
                PaymentEvidenceSubmission.status == "ACCEPTED",
            )
        )
    ).scalar_one_or_none()
    return max(order.amount_paise, received or 0, claimed or 0)


async def _announce(session: AsyncSession, case: RefundCase, event_type: str) -> None:
    await enqueue_event(
        session,
        aggregate_type="refund_case",
        aggregate_id=case.public_id,
        event_type=event_type,
        payload={"refund_id": case.public_id},
    )


# ---- 1. open ------------------------------------------------------------------------------------
async def open_case(
    session: AsyncSession,
    principal: object,
    *,
    ticket_public_id: str,
    order_public_id: str,
    reason: str,
    kind: Literal["REFUND", "PRICING_DISPUTE"] = "REFUND",
) -> str:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    order = (
        await session.execute(
            select(Order)
            .where(Order.public_id == public_id(order_public_id, "ORD"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND)
    ticket = (
        await session.execute(
            select(SupportTicket).where(
                SupportTicket.public_id == public_id(ticket_public_id, "TKT")
            )
        )
    ).scalar_one_or_none()
    if ticket is None or ticket.user_id != order.buyer_user_id:
        raise AppError(ErrorCode.CONFLICT_STATE, "The ticket must be the buyer's own request.")
    if ticket.status == "CLOSED":
        raise AppError(ErrorCode.CONFLICT_STATE, "The buyer's ticket is closed.")
    if order.status not in REFUNDABLE_ORDER_STATUSES or order.buyer_evidence_status != "ACCEPTED":
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "A refund case needs a completed, rejected or cancelled order the buyer paid.",
        )
    cap = await _cap(session, order)
    case_id = uuid7()
    try:
        async with session.begin_nested():
            case_public = await insert_with_public_id(
                session,
                "RFD",
                lambda pid: pg_insert(RefundCase).values(
                    id=case_id,
                    public_id=pid,
                    kind=kind,
                    order_id=order.id,
                    buyer_user_id=order.buyer_user_id,
                    seller_user_id=order.seller_user_id,
                    ticket_id=ticket.id,
                    cap_paise=cap,
                    opened_by=staff.staff_id,
                    opened_reason=reason,
                ),
                constraint="uq_refund_cases_public_id",
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_refund_cases_order_open":
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This order already has an open refund case."
            ) from None
        raise
    case = (await session.execute(select(RefundCase).where(RefundCase.id == case_id))).scalar_one()
    await session.execute(
        pg_insert(RefundCaseEvent).values(
            id=uuid7(),
            refund_case_id=case.id,
            event_code="OPENED",
            to_status="INVESTIGATING",
            actor_type="ADMIN",
            actor_id=staff.staff_id,
            detail={"ticket": ticket.public_id, "kind": kind},
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="refund.opened",
        resource_type="refund_case",
        resource_id=case_public,
        after={
            "order": order.public_id,
            "ticket": ticket.public_id,
            "kind": kind,
            "cap_paise": cap,
        },
        reason=reason,
    )
    await _announce(session, case, "refund.case_opened")
    return case_public


# ---- 2. hold ------------------------------------------------------------------------------------
async def place_hold(
    session: AsyncSession,
    principal: object,
    *,
    refund_public_id: str,
    amount_paise: int,
    reason: str,
) -> str:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    amount = _amount(amount_paise)
    case = await _case(session, refund_public_id)
    if case.status not in {"INVESTIGATING", "AWAITING_SELLER_REFUND"}:
        raise AppError(ErrorCode.CONFLICT_STATE, "A hold is placed while the case is open.")
    if await _active_hold(session, case) is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This case already has an active hold.")
    if amount > case.cap_paise:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A hold cannot exceed the refundable amount.")
    settlement_id = (
        await session.execute(select(Settlement.id).where(Settlement.order_id == case.order_id))
    ).scalar_one_or_none()
    hold_public = await insert_with_public_id(
        session,
        "HLD",
        lambda pid: pg_insert(SellerHold).values(
            id=uuid7(),
            public_id=pid,
            refund_case_id=case.id,
            order_id=case.order_id,
            seller_user_id=case.seller_user_id,
            settlement_id=settlement_id,
            amount_paise=amount,
            placed_by=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_seller_holds_public_id",
    )
    await _event(
        session,
        case,
        "HOLD_PLACED",
        to_status=case.status,
        staff=staff,
        detail={"hold": hold_public, "amount_paise": amount},
    )
    return hold_public


async def release_hold(
    session: AsyncSession, principal: object, *, refund_public_id: str, reason: str
) -> None:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    case = await _case(session, refund_public_id)
    if await _active_hold(session, case) is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "There is no active hold.")
    await _end_hold(session, case, staff, "RELEASED", reason)


# ---- 3. instruct --------------------------------------------------------------------------------
async def instruct_seller(
    session: AsyncSession,
    principal: object,
    *,
    refund_public_id: str,
    amount_paise: int,
    reason: str,
    note: str | None = None,
) -> str:
    """Returns the refund-instruction alert's public ID."""
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    amount = _amount(amount_paise)
    case = await _case(session, refund_public_id)
    if case.status != "INVESTIGATING":
        raise AppError(ErrorCode.CONFLICT_STATE, "The seller was already instructed.")
    if amount > case.cap_paise:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The refund cannot exceed the amount paid.")
    hold = await _active_hold(session, case)
    if hold is None or hold.amount_paise < amount:
        raise AppError(
            ErrorCode.CONFLICT_STATE, "Hold the seller-side amount before instructing a refund."
        )
    await _event(
        session,
        case,
        "INSTRUCTED",
        to_status="AWAITING_SELLER_REFUND",
        staff=staff,
        detail={"amount_paise": amount},
    )
    await _move(session, case, "AWAITING_SELLER_REFUND", refund_amount_paise=amount)
    order_public, seller_public = (
        await session.execute(
            select(Order.public_id, User.public_id)
            .join(User, User.id == Order.seller_user_id)
            .where(Order.id == case.order_id)
        )
    ).one()
    params: dict[str, Any] = {
        "order_id": order_public,
        "case_id": case.public_id,
        "amount_paise": amount,
    }
    if note:
        params["note"] = note
    return await notices.send_alert(
        session,
        staff,
        user_public_id=seller_public,
        template_code="REFUND_INSTRUCTION",
        params=params,
        reason=reason,
        target_type="REFUND",
        target_id=case.public_id,
    )


# ---- 5. verify evidence -------------------------------------------------------------------------
async def verify_evidence(
    session: AsyncSession, principal: object, *, refund_public_id: str, accept: bool, reason: str
) -> str:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    case = await _case(session, refund_public_id)
    if case.status != "AWAITING_SELLER_REFUND":
        raise AppError(ErrorCode.CONFLICT_STATE, "No refund evidence is awaited.")
    clean = (
        await session.execute(
            select(func.count())
            .select_from(RefundEvidence)
            .join(Upload, Upload.id == RefundEvidence.upload_id)
            .where(RefundEvidence.refund_case_id == case.id, Upload.status == "CLEAN")
        )
    ).scalar_one()
    if accept and not clean:
        raise AppError(ErrorCode.CONFLICT_STATE, "No processed refund evidence to accept.")
    if accept:
        await _event(session, case, "EVIDENCE_ACCEPTED", to_status="REFUND_VERIFIED", staff=staff)
        await _move(session, case, "REFUND_VERIFIED")
        return "REFUND_VERIFIED"
    await _event(
        session,
        case,
        "EVIDENCE_REJECTED",
        to_status=case.status,
        staff=staff,
        detail={"reason": reason},
    )
    return case.status


# ---- 6. seller default --------------------------------------------------------------------------
async def record_seller_default(
    session: AsyncSession,
    principal: object,
    *,
    refund_public_id: str,
    reason: str,
) -> RefundOutcome:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    case = await _case(session, refund_public_id)
    if case.status != "AWAITING_SELLER_REFUND" or case.refund_amount_paise is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "The seller has not been instructed.")
    amount = case.refund_amount_paise
    before = await obligation_balance(session, case.seller_user_id)
    entry_id = uuid7()
    await insert_with_public_id(
        session,
        "OBL",
        lambda pid: pg_insert(RefundObligationEntry).values(
            id=entry_id,
            public_id=pid,
            user_id=case.seller_user_id,
            entry_type="REFUND_OBLIGATION",
            amount_paise=-amount,
            refund_case_id=case.id,
            actor_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_refund_obligation_entries_public_id",
    )
    record = await record_adjustment(
        session,
        user_id=case.seller_user_id,
        adjustment_type="REFUND_OBLIGATION",
        amount_paise=-amount,
        case_ref=case.public_id,
        reason=reason,
        staff_id=staff.staff_id,
        old={"obligation_balance_paise": before},
        new={"obligation_balance_paise": before - amount},
        refund_case_id=case.id,
        order_id=case.order_id,
        target_table="ledger.refund_obligation_entries",
        target_ref=entry_id,
    )
    await _event(
        session,
        case,
        "SELLER_DEFAULTED",
        to_status="SELLER_DEFAULTED",
        staff=staff,
        detail={"amount_paise": amount, "adjustment": record},
    )
    await _move(session, case, "SELLER_DEFAULTED")
    seller_public = (
        await session.execute(select(User.public_id).where(User.id == case.seller_user_id))
    ).scalar_one()
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=seller_public,
        event_type="refund.obligation_recorded",
        payload={"refund_id": case.public_id},
    )
    return RefundOutcome("SELLER_DEFAULTED", adjustments=(record,))


# ---- 7. complete, reject ------------------------------------------------------------------------
async def complete(
    session: AsyncSession,
    principal: object,
    *,
    refund_public_id: str,
    reversals_chosen: list[Reversal],
    reason: str,
) -> RefundOutcome:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    case = await _case(session, refund_public_id)
    if case.status not in {"REFUND_VERIFIED", "SELLER_DEFAULTED"}:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "A refund completes after the evidence is verified or the seller's default recorded.",
        )
    order = (
        await session.execute(select(Order).where(Order.id == case.order_id).with_for_update())
    ).scalar_one()
    reversals.validate(reversals_chosen, order)
    applied = await reversals.apply(
        session,
        staff,
        case=case,
        order=order,
        items=reversals_chosen,
        reason=reason,
    )
    for kind, record in applied:
        await _event(
            session,
            case,
            "REVERSAL_APPLIED",
            to_status=case.status,
            staff=staff,
            detail={"kind": kind, "adjustment": record},
        )
    await _end_hold(session, case, staff, "APPLIED", reason)
    await _event(session, case, "RESOLVED", to_status="RESOLVED", staff=staff)
    await _move(
        session,
        case,
        "RESOLVED",
        decision_reason=reason,
        decided_by=staff.staff_id,
        decided_at=func.now(),
    )
    await _announce(session, case, "refund.case_resolved")
    return RefundOutcome("RESOLVED", adjustments=tuple(r for _, r in applied))


async def reject(
    session: AsyncSession, principal: object, *, refund_public_id: str, reason: str
) -> None:
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    case = await _case(session, refund_public_id)
    if case.status not in {"INVESTIGATING", "AWAITING_SELLER_REFUND"}:
        raise AppError(ErrorCode.CONFLICT_STATE, "This refund case can no longer be rejected.")
    await _end_hold(session, case, staff, "RELEASED", reason)
    await _event(session, case, "REJECTED", to_status="REJECTED", staff=staff)
    await _move(
        session,
        case,
        "REJECTED",
        decision_reason=reason,
        decided_by=staff.staff_id,
        decided_at=func.now(),
    )
    await _announce(session, case, "refund.case_rejected")


# ---- obligations --------------------------------------------------------------------------------
async def obligation_balance(session: AsyncSession, user_id: uuid.UUID) -> int:
    value = (
        await session.execute(
            select(func.coalesce(func.sum(RefundObligationEntry.amount_paise), 0)).where(
                RefundObligationEntry.user_id == user_id
            )
        )
    ).scalar_one()
    return int(value)


async def settle_obligation(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    amount_paise: int,
    reason: str,
) -> str:
    """Record that the seller settled (part of) what they owe, as the admin confirmed it
    manually. Never more than is outstanding."""
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    amount = _amount(amount_paise)
    user_ref = public_id(user_public_id, "USR")
    user_id = (
        await session.execute(select(User.id).where(User.public_id == user_ref))
    ).scalar_one_or_none()
    if user_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    before = await obligation_balance(session, user_id)
    if before + amount > 0:
        owed = money_out(max(-before, 0)).display
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            f"This user owes {owed} on refunds, so a settlement can be at most {owed}. To change "
            "a user's balance, use Record an Adjustment.",
        )
    entry = await insert_with_public_id(
        session,
        "OBL",
        lambda pid: pg_insert(RefundObligationEntry).values(
            id=uuid7(),
            public_id=pid,
            user_id=user_id,
            entry_type="SETTLEMENT",
            amount_paise=amount,
            actor_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_refund_obligation_entries_public_id",
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="refund.obligation_settled",
        resource_type="refund_obligation",
        resource_id=entry,
        before={"balance_paise": before},
        after={"balance_paise": before + amount, "user": user_ref},
        reason=reason,
    )
    return entry


async def reverse_obligation(
    session: AsyncSession,
    principal: object,
    *,
    entry_public_id: str,
    reason: str,
) -> str:
    """Undo one obligation recorded in error (it exactly negates it)."""
    staff = require_staff_role(principal, REFUND_ROLES)
    reason = _reason(reason)
    original = (
        await session.execute(
            select(RefundObligationEntry).where(
                RefundObligationEntry.public_id == public_id(entry_public_id, "OBL"),
                RefundObligationEntry.entry_type == "REFUND_OBLIGATION",
            )
        )
    ).scalar_one_or_none()
    if original is None:
        raise AppError(ErrorCode.NOT_FOUND)
    before = await obligation_balance(session, original.user_id)
    if before - original.amount_paise > 0:
        raise AppError(
            ErrorCode.CONFLICT_STATE, "Settlements already cover it; it cannot be reversed."
        )
    try:
        async with session.begin_nested():
            entry = await insert_with_public_id(
                session,
                "OBL",
                lambda pid: pg_insert(RefundObligationEntry).values(
                    id=uuid7(),
                    public_id=pid,
                    user_id=original.user_id,
                    entry_type="REVERSAL",
                    amount_paise=-original.amount_paise,
                    reverses_entry_id=original.id,
                    actor_id=staff.staff_id,
                    reason=reason,
                ),
                constraint="uq_refund_obligation_entries_public_id",
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == "uq_refund_obligation_entries_reverses_entry_id":
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This obligation was already reversed."
            ) from None
        raise
    await record_audit(
        session,
        actor=staff.actor,
        action="refund.obligation_reversed",
        resource_type="refund_obligation",
        resource_id=original.public_id,
        before={"balance_paise": before},
        after={"balance_paise": before - original.amount_paise, "reversal": entry},
        reason=reason,
    )
    return entry
