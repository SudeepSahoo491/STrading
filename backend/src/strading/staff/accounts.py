"""Staff account management by the Super Admin (D-012, D-083 item 1; engineering D-087).

Approve a pending ADMIN after checking the staff ID the invitee reports (it gets **zero
permissions**), suspend an ADMIN (every session ends at once) and restore a suspended one. The
Super Admin can never be suspended (the database refuses it: no one could restore it). Each
change is a status update guarded by the database, an ``admin_user_events`` row and an audit
entry. Staff accounts are never deleted.
"""

from __future__ import annotations

from typing import Final, Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.db.models.staff import AdminUser
from strading.staff.records import clean_reason, record_event, staff_by_public_id
from strading.staff.services import StaffServices
from strading.staff.sessions import revoke_all_sessions

Transition = Literal["APPROVE", "SUSPEND", "RESTORE"]
_TRANSITIONS: Final[dict[str, tuple[str, str, str]]] = {
    # action: (from status, to status, event)
    "APPROVE": ("PENDING_APPROVAL", "ACTIVE", "APPROVED"),
    "SUSPEND": ("ACTIVE", "SUSPENDED", "SUSPENDED"),
    "RESTORE": ("SUSPENDED", "ACTIVE", "RESTORED"),
}


async def change_staff_status(
    session: AsyncSession,
    services: StaffServices,
    principal: object,
    *,
    staff_public_id: str,
    action: Transition,
    reason: str,
) -> str:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = clean_reason(reason)
    target = await staff_by_public_id(session, staff_public_id, for_update=True)
    if target.role != "ADMIN":
        raise AppError(ErrorCode.CONFLICT_STATE, "Only ADMIN accounts change status.")
    expected, new_status, event = _TRANSITIONS[action]
    if target.status != expected:
        raise AppError(ErrorCode.CONFLICT_STATE, "The account is not in a state for this action.")
    now = services.clock()
    values: dict[str, object] = {"status": new_status, "updated_at": now}
    if action == "APPROVE":
        values.update(approved_at=now, approved_by=staff.staff_id)
    await session.execute(update(AdminUser).where(AdminUser.id == target.id).values(**values))
    revoked = 0
    if action == "SUSPEND":
        revoked = await revoke_all_sessions(session, target.id, reason="SUSPENDED", now=now)
    await record_event(
        session, admin_user_id=target.id, event_type=event, actor=staff.actor, reason=reason
    )
    await record_audit(
        session,
        actor=staff.actor,
        action=f"admin.staff_{event.lower()}",
        resource_type="admin_user",
        resource_id=target.public_id,
        before={"status": expected},
        after={"status": new_status, "sessions_revoked": revoked, "permissions": []},
        reason=reason,
    )
    return new_status


async def list_staff(session: AsyncSession, principal: object) -> list[AdminUser]:
    require_staff_role(principal, SUPER_ADMIN_ONLY)
    return list((await session.execute(select(AdminUser).order_by(AdminUser.created_at))).scalars())
