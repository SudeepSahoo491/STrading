"""Staff resale-capacity adjustments (PDF §35, §37; D-039; owner decisions D-078; D-079).

An admin correction is an ``ADMIN`` row in ``ledger.resale_capacity_adjustments`` (built in P5
for this purpose) with the case and the derived total before and after, plus the §37
``ledger.adjustments`` record. SUPER_ADMIN only, with no approval threshold (owner, D-080).
``DELTA`` adds or removes an amount; ``SET_TO_TARGET`` (D-039) records the delta that reaches
the target. The total may become negative; the deficit carries forward (D-054). Never shown to
users as a balance (§79).

**Recorded values only (owner D-084, P10).** The before and after values and the
``SET_TO_TARGET`` target are the *recorded* capacity (``capacity.recorded_total``: everything
but the private SUPER_ADMIN overrides), so a private override never appears in this ordinary
history, and the user's Balance Record shows exactly the target after a ``SET_TO_TARGET``.
The private overrides still add to the effective capacity on top.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.adjustments.ledger import record_adjustment
from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, uuid7
from strading.db.models.capacity import CapacityAdjustment
from strading.db.models.identity import User
from strading.listings import capacity
from strading.support.uploads import public_id

ADJUSTMENT_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080
_CASE_PREFIXES: Final = ("CASE", "TKT", "RFD")
USER_NOTE_MAX: Final = 500
DEFAULT_REASON: Final = "Balance updated by SUPER_ADMIN (no message)"


@dataclass(frozen=True, slots=True)
class CapacityChange:
    capacity_adjustment_id: uuid.UUID
    adjustment_public_id: str
    old_total_paise: int
    new_total_paise: int


async def write_capacity_adjustment(  # noqa: PLR0913 - the §37 fields, keyword-only
    session: AsyncSession,
    staff: StaffPrincipal,
    *,
    user_id: uuid.UUID,
    amount_paise: int,
    case_ref: str | None,
    reason: str,
    kind: str = "DELTA",
    lot_id: uuid.UUID | None = None,
    user_note: str | None = None,
    refund_case_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
) -> CapacityChange:
    """Record one admin capacity entry and its §37 record (the caller authorized it)."""
    if amount_paise == 0:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An adjustment must change the value.")
    await capacity.lock_capacity_scope(session, user_id)
    old_total = await capacity.recorded_total(session, user_id)
    new_total = old_total + amount_paise
    entry_id = uuid7()
    await session.execute(
        pg_insert(CapacityAdjustment).values(
            id=entry_id,
            public_id=new_public_id("ADJ"),
            user_id=user_id,
            lot_id=lot_id,
            case_id=refund_case_id,
            amount_paise=amount_paise,
            adjustment_kind=kind,
            reason=reason,
            user_note=user_note,
            actor_type="ADMIN",
            admin_id=staff.staff_id,
            old_derived_paise=old_total,
            new_derived_paise=new_total,
        )
    )
    record = await record_adjustment(
        session,
        user_id=user_id,
        adjustment_type="RESALE_CAPACITY_ADJUSTMENT",
        amount_paise=amount_paise,
        kind=kind,
        case_ref=case_ref,
        reason=reason,
        staff_id=staff.staff_id,
        old={"capacity_total_paise": old_total},
        new={"capacity_total_paise": new_total},
        refund_case_id=refund_case_id,
        order_id=order_id,
        target_table="ledger.resale_capacity_adjustments",
        target_ref=entry_id,
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="capacity.admin_adjustment",
        resource_type="adjustment",
        resource_id=record,
        before={"capacity_total_paise": old_total},
        after={"capacity_total_paise": new_total, "amount_paise": amount_paise, "kind": kind},
        reason=reason,
    )
    return CapacityChange(entry_id, record, old_total, new_total)


async def adjust_capacity(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    kind: Literal["DELTA", "SET_TO_TARGET"],
    amount_paise: int,
    case_ref: str | None = None,
    reason: str | None = None,
) -> str:
    """A standalone staff correction of a user's resale capacity (§35: for example after a
    verified payment failure or pricing dispute). ``amount_paise`` is the delta for ``DELTA``
    and the target total for ``SET_TO_TARGET``. Returns the §37 adjustment's public ID."""
    staff = require_staff_role(principal, ADJUSTMENT_ROLES)
    # D-153 (owner): the case and the message are optional. A message is shown to the user with
    # this row in their Balance Record; without one the row shows only the amount.
    note = (reason or "").strip() or None
    if note is not None and len(note) > USER_NOTE_MAX:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, f"The message can be at most {USER_NOTE_MAX} characters."
        )
    reason = note or DEFAULT_REASON
    case_ref = (case_ref or "").strip() or None
    if case_ref is not None:
        prefix = case_ref.split("-", 1)[0]
        if prefix not in _CASE_PREFIXES:
            raise AppError(ErrorCode.VALIDATION_ERROR, "An adjustment names its case or ticket.")
        case_ref = public_id(case_ref, prefix)
    user_id = (
        await session.execute(
            select(User.id).where(User.public_id == public_id(user_public_id, "USR"))
        )
    ).scalar_one_or_none()
    if user_id is None:
        raise AppError(ErrorCode.NOT_FOUND)
    await capacity.lock_capacity_scope(session, user_id)
    delta = amount_paise
    if kind == "SET_TO_TARGET":
        delta = amount_paise - await capacity.recorded_total(session, user_id)
    change = await write_capacity_adjustment(
        session,
        staff,
        user_id=user_id,
        amount_paise=delta,
        kind=kind,
        case_ref=case_ref,
        reason=reason,
        user_note=note,
    )
    return change.adjustment_public_id
