"""Referral accountability (PDF §0A, §21A; owner decisions D-069 item 5, D-076 item 1; D-024
approved; engineering specifics D-077). **P7 stored the referral sequence; P8 evaluates.**

The rules, evaluated in the transaction of every qualifying status change of a direct
referral (``BLOCKED``, ``FROZEN`` or ``SUSPENDED``; versioned ``referrals.accountability``):

* **A:** any **10 distinct** direct referrals have ever reached a qualifying status, in any order
  (the set of affected referrals, not the first ten chronologically);
* **B:** referrals **#1, #2, #3 and #4** (the first four serials) have all reached a qualifying
  status (owner D-076; supersedes the PDF's "train-row wise 3").

History decides: a referral counts from its first qualifying status event, and restoring the
referred user never removes it (§21A "do not erase the history"). When a rule first becomes
true, one ``referral_accountability_cases`` row opens for that referrer and rule, with an item
per affected referral (serial, qualifying status event, count at the time), and the system
**automatically freezes the referrer's account and blocks their referral code** (owner answer,
D-076 item 1; reversible). Later qualifying referrals are added to the existing case. An admin
decides the outcome (``decide_case``, service layer; the endpoint is P10). Never permanent.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Final, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.conduct import ReferralAccountabilityCase, ReferralAccountabilityCaseItem
from strading.db.models.identity import User
from strading.db.models.referrals import Referral, ReferralCode
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.orders.policies import required

if TYPE_CHECKING:
    from strading.accounts.status import StatusChange

ACCOUNTABILITY_KEY: Final = "referrals.accountability"
TEN_DISTINCT: Final = "TEN_DISTINCT_RESTRICTED"
FIRST_FOUR: Final = "FIRST_FOUR_RESTRICTED"
SYSTEM_ACTOR: Final = Actor.system("referral-accountability")
# SECURITY_MODEL §4 (proposed): referral-accountability decisions are admin decisions.
ACCOUNTABILITY_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080


class AccountabilityPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    distinct_restricted_threshold: int = Field(strict=True, ge=1, le=1000)
    first_sequence_count: int = Field(strict=True, ge=1, le=100)
    qualifying_statuses: tuple[Literal["BLOCKED", "FROZEN", "SUSPENDED"], ...] = Field(min_length=1)


# Every direct referral in serial order, with its first qualifying status event (if any).
_REFERRALS = text(
    """
    SELECT r.id, r.sequence_no, r.referred_user_id,
           (SELECT e.id FROM core.user_status_events e
            WHERE e.user_id = r.referred_user_id AND e.to_status = ANY(:statuses)
            ORDER BY e.created_at, e.id LIMIT 1) AS first_event_id
    FROM core.referrals r WHERE r.referrer_user_id = :referrer
    ORDER BY r.sequence_no
    """
)


@dataclass(frozen=True, slots=True)
class DirectReferral:
    sequence_no: int
    referred_user_id: uuid.UUID
    referred_status: str
    recorded_at: datetime


async def direct_referrals(
    session: AsyncSession, referrer_user_id: uuid.UUID
) -> list[DirectReferral]:
    """Every direct referral of ``referrer_user_id`` in serial order, with the referred
    account's current status (the P8 evaluator's input)."""
    rows = await session.execute(
        select(Referral.sequence_no, Referral.referred_user_id, User.status, Referral.created_at)
        .join(User, User.id == Referral.referred_user_id)
        .where(Referral.referrer_user_id == referrer_user_id)
        .order_by(Referral.sequence_no)
    )
    return [DirectReferral(*row) for row in rows]


async def referrer_of(session: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    """The one referrer of ``user_id`` (P8 re-evaluates this referrer when the user's status
    changes)."""
    value: uuid.UUID | None = (
        await session.execute(
            select(Referral.referrer_user_id).where(Referral.referred_user_id == user_id)
        )
    ).scalar_one_or_none()
    return value


async def set_code_status(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    status: Literal["ACTIVE", "BLOCKED"],
    actor: Actor,
    reason: str,
) -> bool:
    """Block or unblock a referrer's link (§0A "blocked through admin"; P10 calls this with
    the deciding staff actor). Runs on the admin database role. Returns whether it changed."""
    if not reason.strip():
        raise ValueError("A referral-link decision needs a reason.")
    code = (
        await session.execute(
            update(ReferralCode)
            .where(ReferralCode.user_id == user_id, ReferralCode.status != status)
            .values(status=status, updated_at=func.now())
            .returning(ReferralCode.code)
        )
    ).scalar_one_or_none()
    if code is None:
        return False
    await record_audit(
        session,
        actor=actor,
        action="referral.link_blocked" if status == "BLOCKED" else "referral.link_unblocked",
        resource_type="referral_code",
        resource_id=code,
        after={"status": status},
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="referral_code",
        aggregate_id=code,
        event_type="referral.link_status_changed",
        payload={"status": status},
    )
    return True


# ---- evaluation (P8) ----------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Qualified:
    referral_id: uuid.UUID
    sequence_no: int
    referred_user_id: uuid.UUID
    event_id: uuid.UUID


async def evaluate_referrer(
    session: AsyncSession, change: StatusChange, *, actor: Actor
) -> list[str]:
    """Evaluate the referrer of ``change.user_id`` after a qualifying status change. Returns the
    public IDs of cases opened now (an existing case only gains items)."""
    referrer = await referrer_of(session, change.user_id)
    if referrer is None:
        return []
    policy = (await required(session, ACCOUNTABILITY_KEY, AccountabilityPolicy)).value
    if change.to_status not in policy.qualifying_statuses:
        return []
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"referral-accountability:{referrer}"},
    )
    rows = (
        await session.execute(
            _REFERRALS, {"referrer": referrer, "statuses": list(policy.qualifying_statuses)}
        )
    ).all()
    qualified = [
        _Qualified(row.id, row.sequence_no, row.referred_user_id, row.first_event_id)
        for row in rows
        if row.first_event_id is not None
    ]
    first_n = [row for row in rows if row.sequence_no <= policy.first_sequence_count]
    rules: list[tuple[str, list[_Qualified]]] = []
    if len(qualified) >= policy.distinct_restricted_threshold:
        rules.append((TEN_DISTINCT, qualified))
    if len(first_n) == policy.first_sequence_count and all(
        row.first_event_id is not None for row in first_n
    ):
        rules.append(
            (FIRST_FOUR, [q for q in qualified if q.sequence_no <= policy.first_sequence_count])
        )
    opened: list[str] = []
    for rule_code, items in rules:
        case_id, public_id, created = await _case_for(
            session, referrer, rule_code, len(items), actor
        )
        for item in items:
            await session.execute(
                pg_insert(ReferralAccountabilityCaseItem)
                .values(
                    id=uuid7(),
                    case_id=case_id,
                    referral_id=item.referral_id,
                    referred_user_id=item.referred_user_id,
                    sequence_no=item.sequence_no,
                    status_event_id=item.event_id,
                    qualifying_count_at_time=len(qualified),
                )
                .on_conflict_do_nothing(index_elements=["case_id", "referral_id"])
            )
        if created:
            opened.append(public_id)
            await _freeze_referrer(session, referrer, case_id, rule_code)
    return opened


async def _case_for(
    session: AsyncSession, referrer: uuid.UUID, rule_code: str, count: int, actor: Actor
) -> tuple[uuid.UUID, str, bool]:
    existing = (
        await session.execute(
            select(ReferralAccountabilityCase.id, ReferralAccountabilityCase.public_id).where(
                ReferralAccountabilityCase.referrer_user_id == referrer,
                ReferralAccountabilityCase.rule_code == rule_code,
            )
        )
    ).one_or_none()
    if existing is not None:
        return existing.id, existing.public_id, False
    case_id = uuid7()
    public_id = await insert_with_public_id(
        session,
        "CASE",
        lambda pid: pg_insert(ReferralAccountabilityCase).values(
            id=case_id,
            public_id=pid,
            referrer_user_id=referrer,
            rule_code=rule_code,
            qualifying_count=count,
        ),
        constraint="uq_referral_accountability_cases_public_id",
    )
    referrer_public: str = (
        await session.execute(select(User.public_id).where(User.id == referrer))
    ).scalar_one()
    await record_audit(
        session,
        actor=actor,
        action="referral.accountability_case_opened",
        resource_type="user",
        resource_id=referrer_public,
        after={"case_id": public_id, "rule_code": rule_code, "qualifying_count": count},
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=referrer_public,
        event_type="referral.accountability_case_opened",
        payload={"case_id": public_id, "rule_code": rule_code},
    )
    return case_id, public_id, True


async def _freeze_referrer(
    session: AsyncSession, referrer: uuid.UUID, case_id: uuid.UUID, rule_code: str
) -> None:
    """Owner answer (D-076 item 1): freeze the referrer and block the link at once, pending the
    admin's decision. Both are reversible."""
    from strading.accounts import status as account_status  # noqa: PLC0415 - mutual import

    reason = f"Referral accountability rule {rule_code} reached (PDF §21A; owner D-076)"
    await set_code_status(
        session, user_id=referrer, status="BLOCKED", actor=SYSTEM_ACTOR, reason=reason
    )
    await account_status.restrict(
        session,
        user_id=referrer,
        source="REFERRAL_ACCOUNTABILITY",
        case_type="REFERRAL_ACCOUNTABILITY",
        case_id=case_id,
        reason=reason,
        actor=SYSTEM_ACTOR,
    )


# ---- the admin decision (service layer; the endpoint is P10) -----------------------------------
async def decide_case(
    session: AsyncSession,
    principal: object,
    *,
    case_public_id: str,
    lift_restriction: bool,
    unblock_link: bool,
    reason: str,
) -> None:
    """Decide an open case: lift the referrer's restriction (``LIFT_RESTRICTION``) or keep it
    (``KEEP_RESTRICTED``), and unblock the referral link or keep it blocked. The restriction is
    lifted only when no other accountability case of the referrer is still open."""
    staff: StaffPrincipal = require_staff_role(principal, ACCOUNTABILITY_ROLES)
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    try:
        public_id = normalize_public_id(case_public_id, expected_prefix="CASE")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    case = (
        await session.execute(
            select(ReferralAccountabilityCase)
            .where(ReferralAccountabilityCase.public_id == public_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if case.status != "OPEN":
        raise AppError(ErrorCode.CONFLICT_STATE, "This case is already decided.")
    decision = "LIFT_RESTRICTION" if lift_restriction else "KEEP_RESTRICTED"
    await session.execute(
        update(ReferralAccountabilityCase)
        .where(ReferralAccountabilityCase.id == case.id)
        .values(
            status="DECIDED",
            decision=decision,
            unblock_link=unblock_link,
            decision_reason=cleaned,
            decided_by=staff.staff_id,
            decided_at=func.now(),
        )
    )
    others_open = (
        await session.execute(
            select(func.count())
            .select_from(ReferralAccountabilityCase)
            .where(
                ReferralAccountabilityCase.referrer_user_id == case.referrer_user_id,
                ReferralAccountabilityCase.status == "OPEN",
            )
        )
    ).scalar_one()
    if lift_restriction and not others_open:
        from strading.accounts import status as account_status  # noqa: PLC0415 - mutual import

        await account_status.lift(
            session,
            user_id=case.referrer_user_id,
            source="REFERRAL_ACCOUNTABILITY",
            reason=cleaned,
            actor=staff.actor,
        )
    if unblock_link:
        await set_code_status(
            session,
            user_id=case.referrer_user_id,
            status="ACTIVE",
            actor=staff.actor,
            reason=cleaned,
        )
    referrer_public: str = (
        await session.execute(select(User.public_id).where(User.id == case.referrer_user_id))
    ).scalar_one()
    await record_audit(
        session,
        actor=staff.actor,
        action="referral.accountability_case_decided",
        resource_type="user",
        resource_id=referrer_public,
        after={"case_id": case.public_id, "decision": decision, "unblock_link": unblock_link},
        reason=cleaned,
    )
