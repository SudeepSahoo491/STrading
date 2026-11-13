"""Admin decisions on behaviour intervention cases (PDF §18, §21A; owner decisions D-076; D-077).

Service-layer use cases with **no endpoint** (the admin API is P10, which builds the
``StaffPrincipal`` and requires step-up). They run on the admin database role.

* ``restore_points``: only after the user asked for help on the open case (D-076 item 3). The
  account's **first** restoration is exactly the policy's ``first_restore_tenths`` (+0.5,
  4.0 → 4.5); later restorations are the admin's choice, never above 10.0. It records the
  ``ADMIN_RESTORE`` event, decides the case ``RESTORE_POINTS`` and lifts the
  ``BEHAVIOUR_FLOOR`` restriction, which reactivates the account when nothing else restricts it.
* ``keep_restricted``: decides the case ``KEEP_RESTRICTED``; the restriction stays. A later
  floor event opens a new case.

Nothing here is permanent (D-076 item 2); every decision is audited with its reason.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts import status as account_status
from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.behaviour import points
from strading.behaviour.policies import RECOVERY_KEY, RecoveryPolicy
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id
from strading.db.models.behaviour import AdminInterventionCase
from strading.db.models.conduct import CaseHelpRequest
from strading.db.models.identity import User
from strading.ops.outbox import enqueue_event
from strading.orders.policies import required

# SECURITY_MODEL §4 (proposed): behaviour interventions are admin decisions (§21A "admin may").
BEHAVIOUR_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080


def _public(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


async def _open_case(
    session: AsyncSession, user_public_id: str, case_public_id: str
) -> tuple[uuid.UUID, str, AdminInterventionCase]:
    user = (
        await session.execute(
            select(User.id, User.public_id).where(User.public_id == _public(user_public_id, "USR"))
        )
    ).one_or_none()
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND)
    case = (
        await session.execute(
            select(AdminInterventionCase)
            .where(
                AdminInterventionCase.public_id == _public(case_public_id, "CASE"),
                AdminInterventionCase.user_id == user.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if case.status != "OPEN":
        raise AppError(ErrorCode.CONFLICT_STATE, "This case is already decided.")
    return user.id, user.public_id, case


async def _decide(
    session: AsyncSession, case_id: uuid.UUID, decision: str, reason: str, staff_id: str
) -> None:
    await session.execute(
        update(AdminInterventionCase)
        .where(AdminInterventionCase.id == case_id)
        .values(
            status="DECIDED",
            decision=decision,
            reason=reason,
            decided_by=staff_id,
            decided_at=func.now(),
        )
    )


async def restore_points(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    case_public_id: str,
    amount_tenths: int,
    reason: str,
) -> int:
    """Restore behaviour points on an open case the user asked help for. Returns the new score."""
    staff: StaffPrincipal = require_staff_role(principal, BEHAVIOUR_ROLES)
    reason = _reason(reason)
    user_id, user_public, case = await _open_case(session, user_public_id, case_public_id)
    asked = (
        await session.execute(
            select(
                exists().where(
                    CaseHelpRequest.case_type == "INTERVENTION",
                    CaseHelpRequest.case_id == case.id,
                )
            )
        )
    ).scalar_one()
    if not asked:
        raise AppError(ErrorCode.CONFLICT_STATE, "The user has not asked for help on this case.")
    policy = (await required(session, RECOVERY_KEY, RecoveryPolicy)).value
    current = await points.current_points(session, user_id)
    if await points.restorations(session, user_id) == 0:
        if amount_tenths != policy.first_restore_tenths:
            raise AppError(
                ErrorCode.VALIDATION_ERROR, "The first restoration is exactly +0.5 points."
            )
    elif not 1 <= amount_tenths <= policy.max_points_tenths - current:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The restoration must keep points at most 10.0.")
    if current + amount_tenths > policy.max_points_tenths:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The restoration must keep points at most 10.0.")
    before, after = await points.record_restoration(
        session, user_id=user_id, case_id=case.id, amount_tenths=amount_tenths, actor=staff.actor
    )
    await _decide(session, case.id, "RESTORE_POINTS", reason, staff.staff_id)
    await account_status.lift(
        session, user_id=user_id, source="BEHAVIOUR_FLOOR", reason=reason, actor=staff.actor
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="behaviour.restored",
        resource_type="user",
        resource_id=user_public,
        before={"points_tenths": before},
        after={"points_tenths": after, "case_id": case.public_id},
        reason=reason,
    )
    await enqueue_event(
        session,
        aggregate_type="user",
        aggregate_id=user_public,
        event_type="behaviour.points_restored",
        payload={"case_id": case.public_id, "points_tenths": after},
    )
    return after


async def keep_restricted(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    case_public_id: str,
    reason: str,
) -> None:
    """Decide the case without restoring points: the account stays restricted."""
    staff: StaffPrincipal = require_staff_role(principal, BEHAVIOUR_ROLES)
    reason = _reason(reason)
    _user_id, user_public, case = await _open_case(session, user_public_id, case_public_id)
    await _decide(session, case.id, "KEEP_RESTRICTED", reason, staff.staff_id)
    await record_audit(
        session,
        actor=staff.actor,
        action="behaviour.kept_restricted",
        resource_type="user",
        resource_id=user_public,
        after={"case_id": case.public_id},
        reason=reason,
    )
