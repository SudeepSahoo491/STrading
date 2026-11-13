"""The private SUPER_ADMIN balance override ("Method 2"; owner decisions D-080 item 3, resolved
Q-058, and D-084; engineering D-081). Service layer with no endpoint (the Super Admin panel's
Private Balance Overrides section is P10).

Kept apart from the recorded capacity adjustment ("Method 1", ``adjustments.capacity``), which
appears in the normal histories:

* **SUPER_ADMIN only.** ADMIN (and every other principal) is refused.
* **A signed delta** (owner, D-084): a positive or negative integer amount of paise added to the
  selected user's effective resale capacity. ``SET_TO_TARGET`` is not used for the private
  override. The previous and new totals are computed under the user's capacity lock, so
  concurrent writers cannot interleave.
* **Private.** The effect is one row in ``ledger.capacity_overrides``, which only the admin role
  reads. No reward, commission, capacity-adjustment or §37 adjustment entry, no general
  audit-log row and no outbox event is written, so nothing reaches the user's Balance Record or
  any other history, report, ADMIN view or capacity history.
* **Never untraceable.** Every override writes exactly one record in
  ``audit.capacity_override_audit`` (actor, user, previous and new value, exact time, reason,
  override ID) in its own SHA-256 hash chain set by the database, which refuses to commit an
  override without it.
* **Hide / unhide** (D-083 item 2, D-084): removes a record from, or returns it to, the normal
  Private Balance Overrides list. Visibility only; the effect is unchanged.
* **Revoke / reinstate** (D-084): removes the override's operational effect, or restores it.
  The override and its security record never change.
* Each action is one row in ``audit.capacity_override_actions``, its own append-only hash chain;
  the database allows only a valid change of state. Nothing is ever deleted.
* **Idempotent.** The caller sends a ``request_key``; repeating it returns the original result
  and changes nothing (a different request under the same key is refused).

It counts like every capacity credit: only under ``POOLED`` does it raise a listing ceiling (the
legal gate of D-051 is unchanged).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import TextClause, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.verify import ChainVerification
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.audit import GENESIS_HASH
from strading.db.models.identity import User
from strading.db.models.overrides import (
    CapacityOverride,
    CapacityOverrideAction,
    CapacityOverrideAudit,
)
from strading.db.public_ids import insert_with_public_id
from strading.listings import capacity
from strading.support.uploads import public_id

OVERRIDE_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY
OverrideAction = Literal["HIDE", "UNHIDE", "REVOKE", "REINSTATE"]
_BIGINT_MAX: Final = 9_223_372_036_854_775_807

_CHAIN_BATCH = text(
    "SELECT chain_position, prev_hash, row_hash, audit.compute_override_hash(prev_hash, "
    "chain_position, id, created_at, override_id, override_public_id, actor_staff_id, "
    "target_user_id, target_user_public_id, previous_total_paise, new_total_paise, "
    "amount_paise, kind, reason) AS expected FROM audit.capacity_override_audit "
    "WHERE chain_position > :after ORDER BY chain_position LIMIT :limit"
)
_ACTION_CHAIN_BATCH = text(
    "SELECT chain_position, prev_hash, row_hash, audit.compute_override_action_hash(prev_hash, "
    "chain_position, id, created_at, request_key, override_id, override_public_id, action, "
    "actor_staff_id, reason) AS expected FROM audit.capacity_override_actions "
    "WHERE chain_position > :after ORDER BY chain_position LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class OverrideOutcome:
    override_id: str
    previous_total_paise: int
    new_total_paise: int
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class OverrideState:
    hidden: bool
    active: bool


@dataclass(frozen=True, slots=True)
class OverrideActionOutcome:
    override_id: str
    action: str
    hidden: bool
    active: bool
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class OverrideAuditRecord:
    chain_position: int
    override_id: str
    actor_staff_id: str
    user_id: str
    amount_paise: int
    previous_total_paise: int
    new_total_paise: int
    kind: str
    reason: str
    created_at: datetime
    row_hash: str
    hidden: bool
    active: bool


@dataclass(frozen=True, slots=True)
class OverrideActionRecord:
    chain_position: int
    override_id: str
    action: str
    actor_staff_id: str
    reason: str
    created_at: datetime
    row_hash: str


def _reason(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An override needs a reason.")
    return cleaned


async def override_capacity(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    amount_paise: int,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideOutcome:
    """Apply one private override: ``amount_paise`` is the signed change (D-084)."""
    staff = require_staff_role(principal, OVERRIDE_ROLES)
    reason = _reason(reason)
    if isinstance(amount_paise, bool) or not isinstance(amount_paise, int):
        raise AppError(ErrorCode.VALIDATION_ERROR)
    if amount_paise == 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The override must change the value.")
    if abs(amount_paise) > _BIGINT_MAX // 2:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    user_ref = public_id(user_public_id, "USR")
    user_id = (
        await session.execute(select(User.id).where(User.public_id == user_ref))
    ).scalar_one_or_none()
    if user_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    await capacity.lock_capacity_scope(session, user_id)
    earlier = (
        await session.execute(
            select(CapacityOverride).where(CapacityOverride.request_key == request_key)
        )
    ).scalar_one_or_none()
    if earlier is not None:
        if (earlier.user_id, earlier.staff_id, earlier.amount_paise) != (
            user_id,
            staff.staff_id,
            amount_paise,
        ):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This request key was used for another override."
            )
        return OverrideOutcome(
            earlier.public_id, earlier.previous_total_paise, earlier.new_total_paise, replayed=True
        )
    previous = await capacity.pooled_total(session, user_id)
    override_id = uuid7()
    override_public = await insert_with_public_id(
        session,
        "OVR",
        lambda pid: pg_insert(CapacityOverride).values(
            id=override_id,
            public_id=pid,
            request_key=request_key,
            user_id=user_id,
            kind="DELTA",
            amount_paise=amount_paise,
            previous_total_paise=previous,
            new_total_paise=previous + amount_paise,
            staff_id=staff.staff_id,
            reason=reason,
        ),
        constraint="uq_capacity_overrides_public_id",
    )
    # The one tamper-evident security record (the database sets its chain fields and time).
    await session.execute(
        pg_insert(CapacityOverrideAudit).values(
            id=uuid7(),
            chain_position=0,
            override_id=override_id,
            override_public_id=override_public,
            actor_staff_id=staff.staff_id,
            target_user_id=user_id,
            target_user_public_id=user_ref,
            previous_total_paise=previous,
            new_total_paise=previous + amount_paise,
            amount_paise=amount_paise,
            kind="DELTA",
            reason=reason,
            prev_hash="",
            row_hash="",
        )
    )
    return OverrideOutcome(override_public, previous, previous + amount_paise)


def _states(actions: list[CapacityOverrideAction]) -> dict[uuid.UUID, OverrideState]:
    """Each override's state from its actions, in chain order (visible and active by default)."""
    hidden: dict[uuid.UUID, bool] = {}
    revoked: dict[uuid.UUID, bool] = {}
    for row in sorted(actions, key=lambda a: a.chain_position):
        if row.action in ("HIDE", "UNHIDE"):
            hidden[row.override_id] = row.action == "HIDE"
        else:
            revoked[row.override_id] = row.action == "REVOKE"
    return {
        key: OverrideState(hidden.get(key, False), not revoked.get(key, False))
        for key in hidden.keys() | revoked.keys()
    }


async def _actions_for(
    session: AsyncSession, override_ids: list[uuid.UUID]
) -> list[CapacityOverrideAction]:
    if not override_ids:
        return []
    return list(
        (
            await session.execute(
                select(CapacityOverrideAction).where(
                    CapacityOverrideAction.override_id.in_(override_ids)
                )
            )
        ).scalars()
    )


async def _state(session: AsyncSession, override_id: uuid.UUID) -> OverrideState:
    states = _states(await _actions_for(session, [override_id]))
    return states.get(override_id, OverrideState(hidden=False, active=True))


_ALLOWED: Final[dict[str, tuple[str, bool]]] = {
    # action: (the state field it changes, the value that field must have before)
    "HIDE": ("hidden", False),
    "UNHIDE": ("hidden", True),
    "REVOKE": ("active", True),
    "REINSTATE": ("active", False),
}


async def _act(
    session: AsyncSession,
    principal: object,
    *,
    override_public_id: str,
    action: OverrideAction,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideActionOutcome:
    staff = require_staff_role(principal, OVERRIDE_ROLES)
    reason = _reason(reason)
    reference = public_id(override_public_id, "OVR")
    row = (
        await session.execute(
            select(CapacityOverride).where(CapacityOverride.public_id == reference)
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if action in ("REVOKE", "REINSTATE"):
        # The effect changes the user's capacity: serialize with every other capacity writer.
        await capacity.lock_capacity_scope(session, row.user_id)
    earlier = (
        await session.execute(
            select(CapacityOverrideAction).where(CapacityOverrideAction.request_key == request_key)
        )
    ).scalar_one_or_none()
    if earlier is not None:
        if (earlier.override_id, earlier.action, earlier.actor_staff_id) != (
            row.id,
            action,
            staff.staff_id,
        ):
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This request key was used for another action."
            )
        state = await _state(session, row.id)
        return OverrideActionOutcome(reference, action, state.hidden, state.active, replayed=True)
    state = await _state(session, row.id)
    field, required = _ALLOWED[action]
    if getattr(state, field) != required:
        raise AppError(ErrorCode.CONFLICT_STATE, "The override is already in that state.")
    await session.execute(
        pg_insert(CapacityOverrideAction).values(
            id=uuid7(),
            chain_position=0,
            request_key=request_key,
            override_id=row.id,
            override_public_id=reference,
            action=action,
            actor_staff_id=staff.staff_id,
            reason=reason,
            prev_hash="",
            row_hash="",
        )
    )
    after = await _state(session, row.id)
    return OverrideActionOutcome(reference, action, after.hidden, after.active)


async def hide_override(
    session: AsyncSession,
    principal: object,
    *,
    override_public_id: str,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideActionOutcome:
    """Remove a record from the normal Private Balance Overrides list (visibility only)."""
    return await _act(
        session,
        principal,
        override_public_id=override_public_id,
        action="HIDE",
        reason=reason,
        request_key=request_key,
    )


async def unhide_override(
    session: AsyncSession,
    principal: object,
    *,
    override_public_id: str,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideActionOutcome:
    """Return a hidden record to the normal Private Balance Overrides list."""
    return await _act(
        session,
        principal,
        override_public_id=override_public_id,
        action="UNHIDE",
        reason=reason,
        request_key=request_key,
    )


async def revoke_override(
    session: AsyncSession,
    principal: object,
    *,
    override_public_id: str,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideActionOutcome:
    """Remove the override's operational effect; the override and its record are kept."""
    return await _act(
        session,
        principal,
        override_public_id=override_public_id,
        action="REVOKE",
        reason=reason,
        request_key=request_key,
    )


async def reinstate_override(
    session: AsyncSession,
    principal: object,
    *,
    override_public_id: str,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideActionOutcome:
    """Restore a revoked override's operational effect."""
    return await _act(
        session,
        principal,
        override_public_id=override_public_id,
        action="REINSTATE",
        reason=reason,
        request_key=request_key,
    )


async def override_audit_records(
    session: AsyncSession, principal: object, *, limit: int = 100, include_hidden: bool = False
) -> list[OverrideAuditRecord]:
    """The Private Balance Overrides list (newest first). Hidden records are left out unless
    ``include_hidden`` is set; they are never deleted."""
    require_staff_role(principal, OVERRIDE_ROLES)
    rows = list(
        (
            await session.execute(
                select(CapacityOverrideAudit).order_by(CapacityOverrideAudit.chain_position.desc())
            )
        ).scalars()
    )
    states = _states(await _actions_for(session, [row.override_id for row in rows]))
    records: list[OverrideAuditRecord] = []
    for row in rows:
        state = states.get(row.override_id, OverrideState(hidden=False, active=True))
        if state.hidden and not include_hidden:
            continue
        records.append(
            OverrideAuditRecord(
                chain_position=row.chain_position,
                override_id=row.override_public_id,
                actor_staff_id=row.actor_staff_id,
                user_id=row.target_user_public_id,
                amount_paise=row.amount_paise,
                previous_total_paise=row.previous_total_paise,
                new_total_paise=row.new_total_paise,
                kind=row.kind,
                reason=row.reason,
                created_at=row.created_at,
                row_hash=row.row_hash,
                hidden=state.hidden,
                active=state.active,
            )
        )
        if len(records) >= max(1, min(limit, 500)):
            break
    return records


async def override_action_records(
    session: AsyncSession, principal: object, *, override_public_id: str
) -> list[OverrideActionRecord]:
    """Every hide, unhide, revoke and reinstate of one override, oldest first."""
    require_staff_role(principal, OVERRIDE_ROLES)
    reference = public_id(override_public_id, "OVR")
    rows = (
        await session.execute(
            select(CapacityOverrideAction)
            .where(CapacityOverrideAction.override_public_id == reference)
            .order_by(CapacityOverrideAction.chain_position)
        )
    ).scalars()
    return [
        OverrideActionRecord(
            chain_position=row.chain_position,
            override_id=row.override_public_id,
            action=row.action,
            actor_staff_id=row.actor_staff_id,
            reason=row.reason,
            created_at=row.created_at,
            row_hash=row.row_hash,
        )
        for row in rows
    ]


async def _verify(
    session: AsyncSession, batch: TextClause, batch_size: int, label: str
) -> ChainVerification:
    expected_position, previous_hash, checked = 1, GENESIS_HASH, 0
    while True:
        rows = (
            await session.execute(batch, {"after": expected_position - 1, "limit": batch_size})
        ).all()
        if not rows:
            return ChainVerification(ok=True, rows_checked=checked)
        for position, prev_hash, row_hash, expected in rows:
            if position != expected_position:
                return ChainVerification(False, checked, expected_position, f"{label}missing row")
            if prev_hash != previous_hash:
                return ChainVerification(False, checked, position, f"{label}broken link")
            if row_hash != expected:
                return ChainVerification(False, checked, position, f"{label}content altered")
            previous_hash = row_hash
            expected_position += 1
            checked += 1


async def verify_override_chain(
    session: AsyncSession, principal: object, *, batch_size: int = 1000
) -> ChainVerification:
    """Recompute both chains (the override records, then their actions): any edited, removed,
    inserted or reordered row shows. ``rows_checked`` counts both."""
    require_staff_role(principal, OVERRIDE_ROLES)
    records = await _verify(session, _CHAIN_BATCH, batch_size, "")
    if not records.ok:
        return records
    actions = await _verify(session, _ACTION_CHAIN_BATCH, batch_size, "action chain: ")
    if not actions.ok:
        return ChainVerification(
            False,
            records.rows_checked + actions.rows_checked,
            actions.first_bad_position,
            actions.problem,
        )
    return ChainVerification(ok=True, rows_checked=records.rows_checked + actions.rows_checked)
