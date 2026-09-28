"""Behaviour points for the seller-evidence timers (PDF §0A, §17, §18, §21A; owner decisions
D-056 and D-062 items 5 and 6).

* Points are integer tenths (D-007): everyone starts at 10 (100 tenths). The current value is
  the latest event's ``points_after`` (or the start value): never a mutable balance.
* **Floor 4 (D-062 item 5).** A deduction never takes points below the floor; the event records
  what was actually taken (``floor_applied``), so the history shows every missed step even at
  the floor.
* **Red flag (§0A, §21A).** Reaching 4 or below opens an ``ADMIN_INTERVENTION`` case (one open
  case per account). The case is a work item for staff; P6 applies no restriction by itself
  (Q-006 d stays open).
* **Idempotent (§17).** ``UNIQUE(order_id, rule_code, step_no)``: a retried or duplicated timer
  never deducts twice. All changes for one user are serialized with an advisory lock.

Recovery points, false-UTR incidents and penalties arrive with P8.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.models.behaviour import AdminInterventionCase, BehaviourEvent
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.orders.policies import BehaviourRules


@dataclass(frozen=True, slots=True)
class Deduction:
    event_id: uuid.UUID
    points_before: int
    points_after: int
    floor_applied: bool
    intervention_case: str | None


async def current_points(session: AsyncSession, user_id: uuid.UUID, rules: BehaviourRules) -> int:
    latest = (
        await session.execute(
            select(BehaviourEvent.points_after_tenths)
            .where(BehaviourEvent.user_id == user_id)
            .order_by(BehaviourEvent.created_at.desc(), BehaviourEvent.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return rules.start_points_tenths if latest is None else int(latest)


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
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"behaviour:{user_id}"},
    )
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
    before = await current_points(session, user_id, rules)
    wanted = before + change_tenths
    after = max(wanted, rules.floor_points_tenths) if change_tenths < 0 else wanted
    if change_tenths < 0 and before < rules.floor_points_tenths:
        after = before  # already below the floor (a later policy change): never take more
    event_id = uuid7()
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
            actor_type=actor.actor_type if actor.actor_type in {"SYSTEM", "ADMIN"} else "SYSTEM",
            actor_id=(actor.actor_id or "system")[:64],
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
        case_public_id = await _open_intervention_case(
            session,
            user_id=user_id,
            user_public_id=user_public_id,
            trigger_event_id=event_id,
            points=after,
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
) -> str | None:
    """Red-flag the account (§21A, D-062 item 5): one open case per user."""
    open_case = (
        await session.execute(
            select(AdminInterventionCase.public_id).where(
                AdminInterventionCase.user_id == user_id, AdminInterventionCase.status == "OPEN"
            )
        )
    ).scalar_one_or_none()
    if open_case is not None:
        return None
    public_id = await insert_with_public_id(
        session,
        "CASE",
        lambda pid: pg_insert(AdminInterventionCase).values(
            id=uuid7(),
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
    return public_id
