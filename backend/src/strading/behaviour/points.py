"""Behaviour points: timer deductions, the 4.0 floor and automatic restriction, recovery and
admin restoration (PDF §0A, §17, §18, §21A; owner decisions D-056, D-062, D-076; D-077).

* **Integer tenths** (D-007): everyone starts at 10.0 (100). The score lives in
  ``ledger.behaviour_accounts`` and moves only through ``behaviour_events``: a database guard
  checks that each event starts from the current score and applies it, so the history is one
  unbroken chain. Hard bounds 4.0–10.0 (owner D-076) are database constraints.
* **Timer steps** (§17): 12 h -2.0, 48 h -2.0, every further 24 h -2.0, once per order, rule and
  step (``UNIQUE``), so a duplicate or late delivery never deducts twice. A deduction never goes
  below 4.0; the event records what was actually taken.
* **At the floor** (owner D-076 item 3): the account is **restricted automatically**
  (``BEHAVIOUR_FLOOR``, status ``FROZEN``: no buying, selling or other financial change; sign-in,
  history, rewards, commission and help stay available) and an ``ADMIN_INTERVENTION`` case opens.
  One open case per account; a floor event after the previous case closed opens a new one.
* **Recovery** (D-076): +0.1 to the buyer for a completed purchase and +0.1 to the seller for a
  completed sale (the seller's evidence was accepted and verified before completion), both in
  the §56 finalization transaction; never above 10.0 and at most the daily cap per UTC day
  (versioned policy). Nothing is earned for an unverified UTR.
* **Admin restoration** (D-076): after the user asked for help, the first restoration of the
  account is exactly +0.5 (4.0 → 4.5) and reactivates it; after a later restriction the admin
  chooses the amount or keeps the account restricted. Never permanent (D-076 item 2).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import ColumnClause, DateTime, func, literal_column, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts import status as account_status
from strading.audit.writer import Actor, record_audit
from strading.behaviour.policies import HARD_FLOOR_TENTHS, HARD_MAX_TENTHS, RecoveryPolicy
from strading.core.ids import uuid7
from strading.db.models.behaviour import AdminInterventionCase, BehaviourEvent
from strading.db.models.conduct import BehaviourAccount
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.orders.policies import BehaviourRules

RECOVERY_PURCHASE: Final = "RECOVERY_PURCHASE"
RECOVERY_SALE: Final = "RECOVERY_SALE"
ADMIN_RESTORE: Final = "ADMIN_RESTORE"
RECOVERY_RULES: Final = (RECOVERY_PURCHASE, RECOVERY_SALE)
FLOOR_REASON: Final = "Behaviour points reached the 4.0 floor (PDF §21A; owner D-076)"
_UTC_DAY_START: Final[ColumnClause[datetime]] = literal_column(
    "(date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')",
    type_=DateTime(timezone=True),
)


@dataclass(frozen=True, slots=True)
class Deduction:
    event_id: uuid.UUID
    points_before: int
    points_after: int
    floor_applied: bool
    intervention_case: str | None


@dataclass(frozen=True, slots=True)
class OpenCase:
    case_id: uuid.UUID
    public_id: str
    created: bool


async def _lock(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"behaviour:{user_id}"},
    )


async def current_points(session: AsyncSession, user_id: uuid.UUID) -> int:
    points: int | None = (
        await session.execute(
            select(BehaviourAccount.points_tenths).where(BehaviourAccount.user_id == user_id)
        )
    ).scalar_one_or_none()
    return HARD_MAX_TENTHS if points is None else int(points)


def _actor_columns(actor: Actor) -> tuple[str, str]:
    actor_type = "ADMIN" if actor.actor_type == "ADMIN" else "SYSTEM"
    return actor_type, (actor.actor_id or "system")[:64]


async def apply_step(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_public_id: str,
    order_id: uuid.UUID,
    order_public_id: str,
    rule_code: str,
    step_no: int,
    change_tenths: int,
    rules: BehaviourRules,
    actor: Actor,
) -> Deduction | None:
    """Record one timer step once. Returns ``None`` if it was already recorded."""
    await _lock(session, user_id)
    exists = (
        await session.execute(
            select(BehaviourEvent.id).where(
                BehaviourEvent.order_id == order_id,
                BehaviourEvent.rule_code == rule_code,
                BehaviourEvent.step_no == step_no,
            )
        )
    ).scalar_one_or_none()
    if exists is not None:
        return None
    floor = max(rules.floor_points_tenths, HARD_FLOOR_TENTHS)
    before = await current_points(session, user_id)
    wanted = before + change_tenths
    after = max(wanted, floor) if change_tenths < 0 else min(wanted, HARD_MAX_TENTHS)
    if change_tenths < 0 and before < floor:
        after = before
    event_id = uuid7()
    actor_type, actor_id = _actor_columns(actor)
    await session.execute(
        pg_insert(BehaviourEvent).values(
            id=event_id,
            user_id=user_id,
            order_id=order_id,
            rule_code=rule_code,
            step_no=step_no,
            points_before_tenths=before,
            points_change_tenths=after - before,
            points_after_tenths=after,
            floor_applied=after != wanted,
            actor_type=actor_type,
            actor_id=actor_id,
        )
    )
    await record_audit(
        session,
        actor=actor,
        action="behaviour.deducted",
        resource_type="user",
        resource_id=user_public_id,
        before={"points_tenths": before},
        after={
            "points_tenths": after,
            "rule_code": rule_code,
            "step_no": step_no,
            "order_id": order_public_id,
        },
    )
    case_public_id: str | None = None
    if after <= rules.intervention_at_or_below_tenths:
        case = await _open_intervention_case(
            session,
            user_id=user_id,
            user_public_id=user_public_id,
            trigger_event_id=event_id,
            points=after,
            actor=actor,
        )
        case_public_id = case.public_id if case.created else None
        await account_status.restrict(
            session,
            user_id=user_id,
            source="BEHAVIOUR_FLOOR",
            case_type="INTERVENTION",
            case_id=case.case_id,
            reason=FLOOR_REASON,
            actor=actor,
        )
    return Deduction(event_id, before, after, after != wanted, case_public_id)


async def _open_intervention_case(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_public_id: str,
    trigger_event_id: uuid.UUID,
    points: int,
    actor: Actor,
) -> OpenCase:
    """Red-flag the account (§21A): one open case per user; a new one after the last closed."""
    open_case = (
        await session.execute(
            select(AdminInterventionCase.id, AdminInterventionCase.public_id).where(
                AdminInterventionCase.user_id == user_id, AdminInterventionCase.status == "OPEN"
            )
        )
    ).one_or_none()
    if open_case is not None:
        return OpenCase(open_case.id, open_case.public_id, created=False)
    case_id = uuid7()
    public_id = await insert_with_public_id(
        session,
        "CASE",
        lambda pid: pg_insert(AdminInterventionCase).values(
            id=case_id,
            public_id=pid,
            user_id=user_id,
            trigger_event_id=trigger_event_id,
            points_at_trigger_tenths=points,
        ),
        constraint="uq_admin_intervention_cases_public_id",
    )
    await record_audit(
        session,
        actor=actor,
        action="behaviour.red_flag_raised",
        resource_type="user",
        resource_id=user_public_id,
        after={"case_id": public_id, "points_tenths": points},
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=user_public_id,
        event_type="behaviour.intervention_case_opened",
        payload={"user_id": user_public_id, "case_id": public_id},
    )
    return OpenCase(case_id, public_id, created=True)


async def recovered_today(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Recovery points already earned in the current UTC day (the anti-farming cap)."""
    total: int | None = (
        await session.execute(
            select(func.coalesce(func.sum(BehaviourEvent.points_change_tenths), 0)).where(
                BehaviourEvent.user_id == user_id,
                BehaviourEvent.rule_code.in_(RECOVERY_RULES),
                BehaviourEvent.created_at >= _UTC_DAY_START,
            )
        )
    ).scalar_one()
    return int(total or 0)


async def award_recovery(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    user_public_id: str,
    order_id: uuid.UUID,
    order_public_id: str,
    rule_code: str,
    policy: RecoveryPolicy,
    actor: Actor,
) -> int:
    """+0.1 for a completed order (D-076), capped per UTC day and at 10.0. Called in the §56
    finalization transaction; the guard re-checks that the order is the user's and COMPLETED.
    Returns the points awarded (0 when capped or already awarded)."""
    await _lock(session, user_id)
    already = (
        await session.execute(
            select(BehaviourEvent.id).where(
                BehaviourEvent.order_id == order_id,
                BehaviourEvent.rule_code == rule_code,
                BehaviourEvent.step_no == 1,
            )
        )
    ).scalar_one_or_none()
    if already is not None:
        return 0
    before = await current_points(session, user_id)
    headroom = policy.daily_recovery_cap_tenths - await recovered_today(session, user_id)
    award = min(policy.recovery_step_tenths, headroom, policy.max_points_tenths - before)
    if award <= 0:
        return 0
    actor_type, actor_id = _actor_columns(actor)
    await session.execute(
        pg_insert(BehaviourEvent).values(
            id=uuid7(),
            user_id=user_id,
            order_id=order_id,
            rule_code=rule_code,
            step_no=1,
            points_before_tenths=before,
            points_change_tenths=award,
            points_after_tenths=before + award,
            actor_type=actor_type,
            actor_id=actor_id,
        )
    )
    await record_audit(
        session,
        actor=actor,
        action="behaviour.recovered",
        resource_type="user",
        resource_id=user_public_id,
        before={"points_tenths": before},
        after={
            "points_tenths": before + award,
            "rule_code": rule_code,
            "order_id": order_public_id,
        },
    )
    return award


async def restorations(session: AsyncSession, user_id: uuid.UUID) -> int:
    count: int = (
        await session.execute(
            select(func.count())
            .select_from(BehaviourEvent)
            .where(BehaviourEvent.user_id == user_id, BehaviourEvent.rule_code == ADMIN_RESTORE)
        )
    ).scalar_one()
    return int(count)


async def record_restoration(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    case_id: uuid.UUID,
    amount_tenths: int,
    actor: Actor,
) -> tuple[int, int]:
    """Append the ``ADMIN_RESTORE`` event. Returns ``(before, after)``."""
    await _lock(session, user_id)
    before = await current_points(session, user_id)
    after = before + amount_tenths
    actor_type, actor_id = _actor_columns(actor)
    await session.execute(
        pg_insert(BehaviourEvent).values(
            id=uuid7(),
            user_id=user_id,
            order_id=None,
            rule_code=ADMIN_RESTORE,
            step_no=1,
            points_before_tenths=before,
            points_change_tenths=amount_tenths,
            points_after_tenths=after,
            actor_type=actor_type,
            actor_id=actor_id,
            case_ref=case_id,
        )
    )
    return before, after
