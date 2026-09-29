"""False / non-genuine UTR incidents and the account penalty obligation (PDF §0A, §18, §21A;
owner decisions D-076 item 4, Q-054 resolved; D-077). Service-layer staff use cases with **no
endpoint** (the admin API is P10); they run on the admin database role.

**The incident** (owner D-076): the buyer's order stays unresolved, the buyer asks for help, the
review case opens (D-068) and staff investigate. ``mark_false_utr`` records that staff found the
UTR false or non-genuine. Incidents are numbered per buyer and kept forever (§21A: "do not erase
the history"). The first two carry no penalty. An incident never changes the order, never
deducts behaviour points and is separate from the seller-timeout rules.

**The penalty case** (owner, Q-054): marking the buyer's **third or later** incident opens the
buyer's ``FALSE_UTR_PENALTY`` review case (or adds the incident to the open one). There is **no
formula**: no percentage, fixed amount, minimum or maximum, and nothing in policy
configuration. An authorized admin decides each qualifying incident: ``apply_penalty`` records
the exact amount the admin entered, or ``decide_no_penalty`` records that none is due. The case
is resolved once every incident in it is decided. The only validation is that the amount is a
positive whole number of paise that the ledger can store.

**The obligation**: a penalty is an immutable entry in the separate, account-level
``ledger.account_penalty_entries``, linked to its incident and case; the balance may go negative
and carries forward; rewards, commission and resale capacity are never spent or offset against
it. Every new order records the buyer's outstanding penalty (``orders.outstanding_penalty_paise``,
set by the database) and shows it beside the price; the seller is paid only the listing price,
never the penalty. It stays outstanding until staff record a settlement made through the
platform's approved administrative mechanism (``record_settlement``) or reverse a penalty
(``reverse_penalty``). No money reaches STrading through the app. A penalty never creates
reward, commission, seller earnings or capacity. Every entry is audited with its actor, user,
case, reason and time.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import StaffPrincipal, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.conduct import (
    REVIEW_OPEN,
    AccountPenaltyEntry,
    FalseUtrIncident,
    RiskReviewCase,
)
from strading.db.models.evidence import PaymentReviewCase
from strading.db.models.identity import User
from strading.db.models.orders import Order
from strading.db.public_ids import insert_with_public_id
from strading.fraud import risk
from strading.ops.outbox import enqueue_event

# Owner D-076: the penalty case starts with the third incident.
PENALTY_FROM_INCIDENT: Final = 3
PENALTY_CASE_REASON: Final = "FALSE_UTR_PENALTY"
# The order is unresolved and under staff review (the buyer asked for help, D-068).
MARKABLE_STATUSES: Final = frozenset({"UNDER_REVIEW", "REJECTED", "FROZEN"})
# Who may mark incidents (the payment-review deciders, D-062 item 4, D-064 item 4) and settle.
PENALTY_ROLES: Final[frozenset[StaffRole]] = frozenset({"FINANCE", "ADMIN", "SUPER_ADMIN"})
# Owner Q-054: the admin decides the penalty.
PENALTY_DECISION_ROLES: Final[frozenset[StaffRole]] = frozenset({"ADMIN", "SUPER_ADMIN"})
# The ledger stores BIGINT paise; this is a storage limit, not a policy maximum.
_BIGINT_MAX: Final = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class MarkedIncident:
    incident_id: str
    incident_no: int
    penalty_case_id: str | None  # the admin decides the penalty on this case (Q-054)


def validate_penalty_amount(amount_paise: object) -> int:
    """The admin's exact amount: a positive whole number of paise the ledger can store. No
    formula, minimum or maximum is applied (owner, Q-054)."""
    if (
        not isinstance(amount_paise, int)
        or isinstance(amount_paise, bool)
        or not 1 <= amount_paise <= _BIGINT_MAX
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "Enter a positive penalty amount in paise.")
    return amount_paise


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


def _public(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


async def _lock_user(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"penalty:{user_id}"},
    )


async def outstanding_paise(session: AsyncSession, user_id: uuid.UUID) -> int:
    """The user's outstanding penalty obligation in paise (0 when none)."""
    balance: int = (
        await session.execute(
            select(func.coalesce(func.sum(AccountPenaltyEntry.amount_paise), 0)).where(
                AccountPenaltyEntry.user_id == user_id
            )
        )
    ).scalar_one()
    return max(0, -int(balance))


async def mark_false_utr(
    session: AsyncSession, principal: object, *, order_public_id: str, reason: str
) -> MarkedIncident:
    """Record staff's finding that the buyer's UTR on this order was false or non-genuine. From
    the third incident, the buyer's penalty case opens (or gains this incident); no amount is
    applied here (Q-054)."""
    staff: StaffPrincipal = require_staff_role(principal, PENALTY_ROLES)
    reason = _reason(reason)
    order = (
        await session.execute(
            select(Order)
            .where(Order.public_id == _public(order_public_id, "ORD"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if order.status not in MARKABLE_STATUSES:
        raise AppError(ErrorCode.CONFLICT_STATE, "Only an unresolved order under review.")
    review_case: uuid.UUID | None = (
        await session.execute(
            select(PaymentReviewCase.id)
            .where(PaymentReviewCase.order_id == order.id)
            .order_by(PaymentReviewCase.opened_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if review_case is None:
        raise AppError(ErrorCode.CONFLICT_STATE, "The order has no review case.")
    await _lock_user(session, order.buyer_user_id)
    if (
        await session.execute(
            select(FalseUtrIncident.id).where(FalseUtrIncident.order_id == order.id)
        )
    ).scalar_one_or_none() is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This order is already marked.")
    incident_no = 1 + int(
        (
            await session.execute(
                select(func.coalesce(func.max(FalseUtrIncident.incident_no), 0)).where(
                    FalseUtrIncident.user_id == order.buyer_user_id
                )
            )
        ).scalar_one()
    )
    incident_public = await insert_with_public_id(
        session,
        "FUI",
        lambda pid: pg_insert(FalseUtrIncident).values(
            id=uuid7(),
            public_id=pid,
            user_id=order.buyer_user_id,
            order_id=order.id,
            review_case_id=review_case,
            incident_no=incident_no,
            attempted_amount_paise=order.amount_paise,
            marked_by=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_false_utr_incidents_public_id",
    )
    buyer_public: str = (
        await session.execute(select(User.public_id).where(User.id == order.buyer_user_id))
    ).scalar_one()
    await record_audit(
        session,
        actor=staff.actor,
        action="false_utr.marked",
        resource_type="order",
        resource_id=order.public_id,
        after={"incident_id": incident_public, "incident_no": incident_no, "buyer": buyer_public},
        reason=reason,
    )
    case_public: str | None = None
    if incident_no >= PENALTY_FROM_INCIDENT:
        case_id, case_public, _ = await risk.open_case(
            session,
            subject_type="USER",
            subject_id=order.buyer_user_id,
            reason_code=PENALTY_CASE_REASON,
            risk_class=None,
            blocking=False,
            detail={"incidents": [], "decisions": {}},
            actor=staff.actor,
        )
        case = (
            await session.execute(select(RiskReviewCase).where(RiskReviewCase.id == case_id))
        ).scalar_one()
        detail: dict[str, Any] = dict(case.detail)
        detail["incidents"] = [*detail.get("incidents", []), incident_public]
        detail.setdefault("decisions", {})
        await session.execute(
            update(RiskReviewCase)
            .where(RiskReviewCase.id == case_id)
            .values(detail=detail, updated_at=func.now())
        )
        await enqueue_event(
            session,
            aggregate_type="user",
            aggregate_id=buyer_public,
            event_type="penalty.case_opened",
            payload={"case_id": case_public, "incident_id": incident_public},
        )
    return MarkedIncident(incident_public, incident_no, case_public)


async def _pending_incident(
    session: AsyncSession, incident_public_id: str
) -> tuple[FalseUtrIncident, RiskReviewCase]:
    """A qualifying incident still awaiting the admin's decision, with its open case."""
    incident = (
        await session.execute(
            select(FalseUtrIncident).where(
                FalseUtrIncident.public_id == _public(incident_public_id, "FUI")
            )
        )
    ).scalar_one_or_none()
    if incident is None:
        raise AppError(ErrorCode.NOT_FOUND)
    await _lock_user(session, incident.user_id)
    case = (
        await session.execute(
            select(RiskReviewCase)
            .where(
                RiskReviewCase.subject_type == "USER",
                RiskReviewCase.subject_id == incident.user_id,
                RiskReviewCase.reason_code == PENALTY_CASE_REASON,
                RiskReviewCase.status.in_(REVIEW_OPEN),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    detail = case.detail if case is not None else {}
    if (
        incident.incident_no < PENALTY_FROM_INCIDENT
        or case is None
        or incident.public_id not in detail.get("incidents", [])
        or incident.public_id in detail.get("decisions", {})
    ):
        raise AppError(
            ErrorCode.CONFLICT_STATE, "No penalty decision is pending for this incident."
        )
    return incident, case


async def _record_decision(
    session: AsyncSession, case: RiskReviewCase, incident: str, decision: str, staff_id: str
) -> None:
    """Note the incident's decision on the case; resolve the case once all are decided."""
    detail: dict[str, Any] = dict(case.detail)
    decisions = {**detail.get("decisions", {}), incident: decision}
    detail["decisions"] = decisions
    done = all(i in decisions for i in detail.get("incidents", []))
    values: dict[str, Any] = {"detail": detail, "updated_at": func.now()}
    if done:
        values.update(
            status="RESOLVED",
            decision="PENALTY_DECIDED",
            decision_reason="Every qualifying incident decided by an admin",
            decided_by=staff_id,
            decided_at=func.now(),
        )
    await session.execute(
        update(RiskReviewCase).where(RiskReviewCase.id == case.id).values(**values)
    )


async def apply_penalty(
    session: AsyncSession,
    principal: object,
    *,
    incident_public_id: str,
    amount_paise: int,
    reason: str,
) -> str:
    """Record the exact penalty an admin entered for one qualifying incident (owner, Q-054).
    Returns the penalty entry's public ID."""
    staff: StaffPrincipal = require_staff_role(principal, PENALTY_DECISION_ROLES)
    amount = validate_penalty_amount(amount_paise)
    reason = _reason(reason)
    incident, case = await _pending_incident(session, incident_public_id)
    entry = await insert_with_public_id(
        session,
        "PEN",
        lambda pid: pg_insert(AccountPenaltyEntry).values(
            id=uuid7(),
            public_id=pid,
            user_id=incident.user_id,
            entry_type="FALSE_UTR_PENALTY",
            amount_paise=-amount,
            incident_id=incident.id,
            case_id=case.id,
            basis_amount_paise=incident.attempted_amount_paise,
            actor_type="ADMIN",
            actor_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_account_penalty_entries_public_id",
    )
    await _record_decision(session, case, incident.public_id, f"PENALTY:{entry}", staff.staff_id)
    buyer_public: str = (
        await session.execute(select(User.public_id).where(User.id == incident.user_id))
    ).scalar_one()
    await record_audit(
        session,
        actor=staff.actor,
        action="penalty.applied",
        resource_type="user",
        resource_id=buyer_public,
        after={
            "entry_id": entry,
            "amount_paise": -amount,
            "incident_id": incident.public_id,
            "case_id": case.public_id,
        },
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=buyer_public,
        event_type="penalty.applied",
        payload={"entry_id": entry, "amount_paise": amount},
    )
    return entry


async def decide_no_penalty(
    session: AsyncSession, principal: object, *, incident_public_id: str, reason: str
) -> None:
    """The admin decides that no penalty is due for this qualifying incident (audited)."""
    staff: StaffPrincipal = require_staff_role(principal, PENALTY_DECISION_ROLES)
    reason = _reason(reason)
    incident, case = await _pending_incident(session, incident_public_id)
    await _record_decision(session, case, incident.public_id, "NO_PENALTY", staff.staff_id)
    buyer_public: str = (
        await session.execute(select(User.public_id).where(User.id == incident.user_id))
    ).scalar_one()
    await record_audit(
        session,
        actor=staff.actor,
        action="penalty.not_applied",
        resource_type="user",
        resource_id=buyer_public,
        after={"incident_id": incident.public_id, "case_id": case.public_id},
        reason=reason,
    )


async def record_settlement(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    amount_paise: int,
    reason: str,
) -> str:
    """Record a settlement of the outstanding penalty (never more than is outstanding)."""
    staff: StaffPrincipal = require_staff_role(principal, PENALTY_ROLES)
    reason = _reason(reason)
    user_id: uuid.UUID | None = (
        await session.execute(
            select(User.id).where(User.public_id == _public(user_public_id, "USR"))
        )
    ).scalar_one_or_none()
    if user_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    await _lock_user(session, user_id)
    if not 1 <= amount_paise <= await outstanding_paise(session, user_id):
        raise AppError(ErrorCode.VALIDATION_ERROR, "A settlement covers at most what is owed.")
    entry = await insert_with_public_id(
        session,
        "PEN",
        lambda pid: pg_insert(AccountPenaltyEntry).values(
            id=uuid7(),
            public_id=pid,
            user_id=user_id,
            entry_type="SETTLEMENT",
            amount_paise=amount_paise,
            actor_type="ADMIN",
            actor_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_account_penalty_entries_public_id",
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="penalty.settled",
        resource_type="user",
        resource_id=_public(user_public_id, "USR"),
        after={"entry_id": entry, "amount_paise": amount_paise},
        reason=reason,
    )
    return entry


async def reverse_penalty(
    session: AsyncSession, principal: object, *, penalty_entry_id: str, reason: str
) -> str:
    """Exactly undo one penalty (a correction); never turns the obligation into a credit."""
    staff: StaffPrincipal = require_staff_role(principal, PENALTY_ROLES)
    reason = _reason(reason)
    penalty = (
        await session.execute(
            select(AccountPenaltyEntry).where(
                AccountPenaltyEntry.public_id == _public(penalty_entry_id, "PEN"),
                AccountPenaltyEntry.entry_type == "FALSE_UTR_PENALTY",
            )
        )
    ).scalar_one_or_none()
    if penalty is None:
        raise AppError(ErrorCode.NOT_FOUND)
    await _lock_user(session, penalty.user_id)
    if -penalty.amount_paise > await outstanding_paise(session, penalty.user_id):
        raise AppError(ErrorCode.CONFLICT_STATE, "The penalty is already settled.")
    entry = await insert_with_public_id(
        session,
        "PEN",
        lambda pid: pg_insert(AccountPenaltyEntry).values(
            id=uuid7(),
            public_id=pid,
            user_id=penalty.user_id,
            entry_type="REVERSAL",
            amount_paise=-penalty.amount_paise,
            reverses_entry_id=penalty.id,
            actor_type="ADMIN",
            actor_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_account_penalty_entries_public_id",
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="penalty.reversed",
        resource_type="penalty_entry",
        resource_id=penalty.public_id,
        after={"entry_id": entry, "amount_paise": -penalty.amount_paise},
        reason=reason,
    )
    return entry
