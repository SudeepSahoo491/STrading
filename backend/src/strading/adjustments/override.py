"""The secret SUPER_ADMIN capacity override (owner decision D-080 item 3, resolved Q-058;
engineering D-081). Service layer with no endpoint (the Super Admin panel is P10).

A hidden business feature, kept apart from every recorded financial operation:

* **SUPER_ADMIN only.** ADMIN (and every other principal) is refused.
* **Set or change** a selected user's internal capacity: ``SET_TO_TARGET`` (the new total) or
  ``DELTA`` (a signed change). The previous and new totals are computed under the user's
  capacity lock, so concurrent writers cannot interleave.
* **Hidden.** The effect is one row in ``ledger.capacity_overrides``, which only the admin role
  reads. No reward, commission, capacity-adjustment or §37 adjustment entry, no general
  audit-log row and no outbox event is written, so nothing reaches Balance History, Reward
  History, Commission History, reports, ADMIN views or capacity history. The user sees only the
  resulting capacity figure, with no calculation.
* **Never untraceable.** Every override writes exactly one record in
  ``audit.capacity_override_audit``: the actor, the user, the previous and new value, the exact
  time, the reason and the override ID, in its own SHA-256 hash chain set by the database. The
  database refuses to commit an override without it. Only SUPER_ADMIN reads these records
  (``override_audit_records``, ``verify_override_chain``). The records are append-only for every
  role: no delete path exists.
* **Idempotent.** The caller sends a ``request_key``; repeating it returns the original override
  and changes nothing (a different request under the same key is refused).

It counts like every capacity credit: only under ``POOLED`` does it raise a listing ceiling (the
legal gate of D-051 is unchanged).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.verify import ChainVerification
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.audit import GENESIS_HASH
from strading.db.models.identity import User
from strading.db.models.overrides import CapacityOverride, CapacityOverrideAudit
from strading.db.public_ids import insert_with_public_id
from strading.listings import capacity
from strading.support.uploads import public_id

OVERRIDE_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY
OverrideKind = Literal["DELTA", "SET_TO_TARGET"]
_BIGINT_MAX: Final = 9_223_372_036_854_775_807

_CHAIN_BATCH = text(
    "SELECT chain_position, prev_hash, row_hash, audit.compute_override_hash(prev_hash, "
    "chain_position, id, created_at, override_id, override_public_id, actor_staff_id, "
    "target_user_id, target_user_public_id, previous_total_paise, new_total_paise, "
    "amount_paise, kind, reason) AS expected FROM audit.capacity_override_audit "
    "WHERE chain_position > :after ORDER BY chain_position LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class OverrideOutcome:
    override_id: str
    previous_total_paise: int
    new_total_paise: int
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class OverrideAuditRecord:
    chain_position: int
    override_id: str
    actor_staff_id: str
    user_id: str
    previous_total_paise: int
    new_total_paise: int
    kind: str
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
    kind: OverrideKind,
    amount_paise: int,
    reason: str,
    request_key: uuid.UUID,
) -> OverrideOutcome:
    """Apply one secret override. ``amount_paise`` is the new total for ``SET_TO_TARGET`` and
    the signed change for ``DELTA``."""
    staff = require_staff_role(principal, OVERRIDE_ROLES)
    reason = _reason(reason)
    if kind not in {"DELTA", "SET_TO_TARGET"}:
        raise AppError(ErrorCode.VALIDATION_ERROR)
    if isinstance(amount_paise, bool) or not isinstance(amount_paise, int):
        raise AppError(ErrorCode.VALIDATION_ERROR)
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
        same = (
            earlier.user_id == user_id
            and earlier.kind == kind
            and earlier.staff_id == staff.staff_id
            and (
                earlier.new_total_paise == amount_paise
                if kind == "SET_TO_TARGET"
                else earlier.amount_paise == amount_paise
            )
        )
        if not same:
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This request key was used for another override."
            )
        return OverrideOutcome(
            earlier.public_id, earlier.previous_total_paise, earlier.new_total_paise, replayed=True
        )
    previous = await capacity.pooled_total(session, user_id)
    delta = amount_paise - previous if kind == "SET_TO_TARGET" else amount_paise
    if delta == 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The override must change the value.")
    override_id = uuid7()
    override_public = await insert_with_public_id(
        session,
        "OVR",
        lambda pid: pg_insert(CapacityOverride).values(
            id=override_id,
            public_id=pid,
            request_key=request_key,
            user_id=user_id,
            kind=kind,
            amount_paise=delta,
            previous_total_paise=previous,
            new_total_paise=previous + delta,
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
            new_total_paise=previous + delta,
            amount_paise=delta,
            kind=kind,
            reason=reason,
            prev_hash="",
            row_hash="",
        )
    )
    return OverrideOutcome(override_public, previous, previous + delta)


async def override_audit_records(
    session: AsyncSession, principal: object, *, limit: int = 100
) -> list[OverrideAuditRecord]:
    """The Super Admin security area's view of the override records (newest first)."""
    require_staff_role(principal, OVERRIDE_ROLES)
    rows = (
        await session.execute(
            select(CapacityOverrideAudit)
            .order_by(CapacityOverrideAudit.chain_position.desc())
            .limit(max(1, min(limit, 500)))
        )
    ).scalars()
    return [
        OverrideAuditRecord(
            chain_position=row.chain_position,
            override_id=row.override_public_id,
            actor_staff_id=row.actor_staff_id,
            user_id=row.target_user_public_id,
            previous_total_paise=row.previous_total_paise,
            new_total_paise=row.new_total_paise,
            kind=row.kind,
            reason=row.reason,
            created_at=row.created_at,
            row_hash=row.row_hash,
        )
        for row in rows
    ]


async def verify_override_chain(
    session: AsyncSession, principal: object, *, batch_size: int = 1000
) -> ChainVerification:
    """Recompute the override chain: any edited, removed, inserted or reordered record shows."""
    require_staff_role(principal, OVERRIDE_ROLES)
    expected_position, previous_hash, checked = 1, GENESIS_HASH, 0
    while True:
        rows = (
            await session.execute(
                _CHAIN_BATCH, {"after": expected_position - 1, "limit": batch_size}
            )
        ).all()
        if not rows:
            return ChainVerification(ok=True, rows_checked=checked)
        for position, prev_hash, row_hash, expected in rows:
            if position != expected_position:
                return ChainVerification(False, checked, expected_position, "missing row")
            if prev_hash != previous_hash:
                return ChainVerification(False, checked, position, "broken link")
            if row_hash != expected:
                return ChainVerification(False, checked, position, "content altered")
            previous_hash = row_hash
            expected_position += 1
            checked += 1
