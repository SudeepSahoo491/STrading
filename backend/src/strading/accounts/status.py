"""Account status changes and restrictions (PDF §0A, §21A; owner decisions D-073, D-076; D-077).

**One path for every status change.** ``change_status`` calls the trusted database function
``core.change_user_status``, which writes the ``user_status_events`` row and the new status in
the same statement (a guard rejects any other status change, for every role). Then, in the
caller's transaction:

* the P7 promotional-bonus hook (``first_1000.apply_account_status``): a temporary restriction
  locks the bonus, a return to ``ACTIVE`` restores it (D-073; there is no permanent
  restriction, so no revocation, D-076 item 2);
* referral accountability for the account's referrer, when the new status qualifies
  (``BLOCKED``, ``FROZEN`` or ``SUSPENDED``; D-076 item 1).

**Restrictions** say *why* an account is restricted and link the case that decides it
(``BEHAVIOUR_FLOOR``, ``REFERRAL_ACCOUNTABILITY``, ``ADMIN_DECISION``). ``restrict`` records one
(at most one active per source) and freezes an active account; ``lift`` lifts one and returns
the account to ``ACTIVE`` only when no other restriction remains and the account was frozen by
restrictions (an admin's own ``BLOCKED`` or ``SUSPENDED`` decision is never undone here).
A restricted account keeps signing in: history, rewards, commission and help stay available
(D-076 item 3). Nothing here is permanent (D-076 item 2).

Runs on the admin database role (workers, finalization, staff use cases).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import uuid7
from strading.db.models.conduct import AccountRestriction, UserStatusEvent
from strading.db.models.identity import User
from strading.ops.outbox import enqueue_event

RestrictionSource = Literal["BEHAVIOUR_FLOOR", "REFERRAL_ACCOUNTABILITY", "ADMIN_DECISION"]
# Owner D-076 item 1: the statuses that count for referral accountability.
QUALIFYING_STATUSES: Final = frozenset({"BLOCKED", "FROZEN", "SUSPENDED"})
RESTRICTED_PREFIX: Final = "RESTRICTED_"

_CHANGE = text(
    "SELECT core.change_user_status(:user_id, :to_status, :reason_code, :reason, "
    ":actor_type, :actor_id, :case_ref)"
)


@dataclass(frozen=True, slots=True)
class StatusChange:
    event_id: uuid.UUID
    user_id: uuid.UUID
    from_status: str
    to_status: str


def _actor_columns(actor: Actor) -> tuple[str, str]:
    actor_type = "ADMIN" if actor.actor_type == "ADMIN" else "SYSTEM"
    return actor_type, (actor.actor_id or actor_type.lower())[:64]


async def change_status(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    to_status: str,
    reason_code: str,
    reason: str,
    actor: Actor,
    case_ref: uuid.UUID | None = None,
) -> StatusChange | None:
    """Move the account to ``to_status`` with its event and hooks. ``None`` if already there."""
    actor_type, actor_id = _actor_columns(actor)
    event_id: uuid.UUID | None = (
        await session.execute(
            _CHANGE,
            {
                "user_id": user_id,
                "to_status": to_status,
                "reason_code": reason_code,
                "reason": reason,
                "actor_type": actor_type,
                "actor_id": actor_id,
                "case_ref": case_ref,
            },
        )
    ).scalar_one()
    if event_id is None:
        return None
    event = (
        await session.execute(select(UserStatusEvent).where(UserStatusEvent.id == event_id))
    ).scalar_one()
    public_id: str = (
        await session.execute(select(User.public_id).where(User.id == user_id))
    ).scalar_one()
    change = StatusChange(event_id, user_id, event.from_status, event.to_status)
    await record_audit(
        session,
        actor=actor,
        action="account.status_changed",
        resource_type="user",
        resource_id=public_id,
        before={"status": change.from_status},
        after={"status": change.to_status, "reason_code": reason_code},
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=public_id,
        event_type="user.status_changed",
        payload={"status": change.to_status, "reason_code": reason_code},
    )
    # Deferred imports: both modules call back into this one.
    from strading.promotions import first_1000  # noqa: PLC0415
    from strading.referrals import accountability  # noqa: PLC0415

    await first_1000.apply_account_status(
        session,
        user_id=user_id,
        new_status=change.to_status,
        actor=actor,
        reason=reason,
        cause_ref=event_id,
    )
    if change.to_status in QUALIFYING_STATUSES:
        await accountability.evaluate_referrer(session, change, actor=actor)
    return change


async def active_restrictions(session: AsyncSession, user_id: uuid.UUID) -> list[str]:
    rows = await session.execute(
        select(AccountRestriction.source).where(
            AccountRestriction.user_id == user_id, AccountRestriction.lifted_at.is_(None)
        )
    )
    return sorted(rows.scalars())


async def restrict(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    source: RestrictionSource,
    case_type: str | None,
    case_id: uuid.UUID | None,
    reason: str,
    actor: Actor,
) -> bool:
    """Record the restriction (once per active source) and freeze an active account.
    Returns whether a new restriction was recorded."""
    actor_type, actor_id = _actor_columns(actor)
    inserted = (
        await session.execute(
            pg_insert(AccountRestriction)
            .values(
                id=uuid7(),
                user_id=user_id,
                source=source,
                case_type=case_type,
                case_id=case_id,
                reason=reason,
                actor_type=actor_type,
                actor_id=actor_id,
            )
            .on_conflict_do_nothing(
                index_elements=["user_id", "source"], index_where=text("lifted_at IS NULL")
            )
            .returning(AccountRestriction.id)
        )
    ).scalar_one_or_none()
    status: str = (
        await session.execute(select(User.status).where(User.id == user_id).with_for_update())
    ).scalar_one()
    if inserted is not None:
        public_id: str = (
            await session.execute(select(User.public_id).where(User.id == user_id))
        ).scalar_one()
        await record_audit(
            session,
            actor=actor,
            action="account.restricted",
            resource_type="user",
            resource_id=public_id,
            after={"source": source, "case_type": case_type},
            reason=reason,
        )
    if status == "ACTIVE":
        await change_status(
            session,
            user_id=user_id,
            to_status="FROZEN",
            reason_code=f"{RESTRICTED_PREFIX}{source}",
            reason=reason,
            actor=actor,
            case_ref=case_id,
        )
    return inserted is not None


async def lift(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    source: RestrictionSource,
    reason: str,
    actor: Actor,
) -> bool:
    """Lift the active restriction of ``source``. The account returns to ``ACTIVE`` only when
    no restriction remains and it was frozen by restrictions. Returns whether one was lifted."""
    lifted = (
        await session.execute(
            update(AccountRestriction)
            .where(
                AccountRestriction.user_id == user_id,
                AccountRestriction.source == source,
                AccountRestriction.lifted_at.is_(None),
            )
            .values(
                lifted_at=func.now(),
                lifted_by=_actor_columns(actor)[1],
                lift_reason=reason,
            )
            .returning(AccountRestriction.id)
        )
    ).scalar_one_or_none()
    if lifted is None:
        return False
    user = (
        await session.execute(
            select(User.public_id, User.status, User.status_event_id)
            .where(User.id == user_id)
            .with_for_update()
        )
    ).one()
    await record_audit(
        session,
        actor=actor,
        action="account.restriction_lifted",
        resource_type="user",
        resource_id=user.public_id,
        after={"source": source},
        reason=reason,
    )
    if user.status != "FROZEN" or await active_restrictions(session, user_id):
        return True
    frozen_by: str | None = (
        None
        if user.status_event_id is None
        else (
            await session.execute(
                select(UserStatusEvent.reason_code).where(
                    UserStatusEvent.id == user.status_event_id
                )
            )
        ).scalar_one()
    )
    if frozen_by is not None and frozen_by.startswith(RESTRICTED_PREFIX):
        await change_status(
            session,
            user_id=user_id,
            to_status="ACTIVE",
            reason_code="RESTRICTIONS_LIFTED",
            reason=reason,
            actor=actor,
        )
    return True
