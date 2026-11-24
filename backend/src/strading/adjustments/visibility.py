"""Normal Balance/Capacity Adjustments: the admin history of recorded adjustments, and hiding one
from the normal admin views (owner D-039, D-084; migration 0014; engineering D-087).

**Method 1** adjustments (and every other §37 record: refund reversals, obligations, licence
corrections) are listed here one by one, each with its before and after values, case, reason,
actor and time. "Deleting" one (D-039) only **hides it from the normal admin views**: the
adjustment and its effect stay, on the user's side as well (the user's Balance Record still
shows it), and only SUPER_ADMIN can see hidden entries or unhide them. Each hide and unhide is
an append-only ``audit.adjustment_visibility_events`` row (a trigger allows only a valid change
of state) plus an audit entry. Nothing is ever erased.

The private SUPER_ADMIN overrides (Method 2) are never listed here (D-084).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Select, and_, exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.identity import User
from strading.db.models.refunds import Adjustment
from strading.db.models.staff import AdjustmentVisibilityEvent


@dataclass(frozen=True, slots=True)
class AdjustmentRecord:
    adjustment_id: str
    user_id: str
    adjustment_type: str
    kind: str
    amount_paise: int | None
    case_ref: str | None
    reason: str
    staff_id: str
    old_derived: dict[str, Any]
    new_derived: dict[str, Any]
    created_at: datetime
    hidden: bool


def _hidden_clause() -> Any:
    """``True`` when the latest visibility event of the adjustment is ``HIDE``."""
    later = aliased(AdjustmentVisibilityEvent)
    latest = aliased(AdjustmentVisibilityEvent)
    return exists().where(
        latest.adjustment_id == Adjustment.id,
        latest.action == "HIDE",
        ~exists().where(and_(later.adjustment_id == latest.adjustment_id, later.seq > latest.seq)),
    )


def adjustments_query(*, user_id: uuid.UUID | None, include_hidden: bool) -> Select[Any]:
    hidden = _hidden_clause()
    statement = select(Adjustment, User.public_id.label("user_public_id"), hidden.label("hidden"))
    statement = statement.join(User, User.id == Adjustment.user_id)
    if user_id is not None:
        statement = statement.where(Adjustment.user_id == user_id)
    if not include_hidden:
        statement = statement.where(~hidden)
    return statement


def to_record(row: Any) -> AdjustmentRecord:
    adjustment: Adjustment = row.Adjustment
    return AdjustmentRecord(
        adjustment_id=adjustment.public_id,
        user_id=row.user_public_id,
        adjustment_type=adjustment.adjustment_type,
        kind=adjustment.kind,
        amount_paise=adjustment.amount_paise,
        case_ref=adjustment.case_ref,
        reason=adjustment.reason,
        staff_id=adjustment.staff_id,
        old_derived=dict(adjustment.old_derived),
        new_derived=dict(adjustment.new_derived),
        created_at=adjustment.created_at,
        hidden=bool(row.hidden),
    )


def check_include_hidden(principal: object, include_hidden: bool) -> None:
    """D-039: only SUPER_ADMIN sees hidden adjustments."""
    if include_hidden:
        require_staff_role(principal, SUPER_ADMIN_ONLY)


async def change_visibility(
    session: AsyncSession,
    principal: object,
    *,
    adjustment_public_id: str,
    action: Literal["HIDE", "UNHIDE"],
    reason: str,
) -> bool:
    """Hide or unhide one adjustment in the normal admin views. Returns the new hidden state."""
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = reason.strip()
    if not reason or len(reason) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A reason is required.")
    try:
        public_id = normalize_public_id(adjustment_public_id, expected_prefix="ADJ")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    adjustment_id = (
        await session.execute(select(Adjustment.id).where(Adjustment.public_id == public_id))
    ).scalar_one_or_none()
    if adjustment_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    try:
        async with session.begin_nested():
            await session.execute(
                pg_insert(AdjustmentVisibilityEvent).values(
                    id=uuid7(),
                    adjustment_id=adjustment_id,
                    action=action,
                    actor_staff_id=staff.staff_id,
                    reason=reason,
                )
            )
    except IntegrityError:
        raise AppError(
            ErrorCode.CONFLICT_STATE,
            "The adjustment is already hidden." if action == "HIDE" else "It is not hidden.",
        ) from None
    await record_audit(
        session,
        actor=staff.actor,
        action=f"adjustment.{action.lower()}",
        resource_type="adjustment",
        resource_id=public_id,
        reason=reason,
    )
    return action == "HIDE"
