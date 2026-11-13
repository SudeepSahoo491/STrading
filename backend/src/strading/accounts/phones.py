"""The blocked-phone list (B4; owner decision D-076 item 7). Service-layer staff use cases with
no endpoint (P10 builds the admin API); they run on the admin database role.

A block is an audited row in ``core.blocked_phones`` keyed by the phone's lookup hash (never the
number itself); it is lifted, never deleted. Sign-in verification refuses a blocked phone with
the generic failure, and ``/v1/auth/start`` answers identically for every phone, so the list
cannot be probed. This is for the later account-level blocked or deactivated path: a
behaviour-restricted account is **never** phone-blocked, so it keeps sign-in for its history,
rewards, commission and help (D-076 item 7). Account deletion is not built here (Q-022, Q-053).
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, StaffRole, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.conduct import BlockedPhone
from strading.db.models.identity import User

PHONE_BLOCK_ROLES: Final[frozenset[StaffRole]] = SUPER_ADMIN_ONLY  # D-080


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


async def _phone_hash(session: AsyncSession, user_public_id: str) -> tuple[bytes, str]:
    try:
        public_id = normalize_public_id(user_public_id, expected_prefix="USR")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    row = (
        await session.execute(
            select(User.phone_lookup_hash, User.public_id).where(User.public_id == public_id)
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return row.phone_lookup_hash, row.public_id


async def block_phone(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> None:
    """Block the account's phone from signing in (or registering again)."""
    staff: StaffPrincipal = require_staff_role(principal, PHONE_BLOCK_ROLES)
    reason = _reason(reason)
    lookup_hash, public_id = await _phone_hash(session, user_public_id)
    try:
        async with session.begin_nested():
            await session.execute(
                pg_insert(BlockedPhone).values(
                    id=uuid7(),
                    phone_lookup_hash=lookup_hash,
                    reason=reason,
                    blocked_by=staff.staff_id,
                )
            )
    except IntegrityError:
        raise AppError(ErrorCode.CONFLICT_STATE, "This phone is already blocked.") from None
    await record_audit(
        session,
        actor=staff.actor,
        action="phone.blocked",
        resource_type="user",
        resource_id=public_id,
        reason=reason,
    )


async def lift_phone_block(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> bool:
    staff: StaffPrincipal = require_staff_role(principal, PHONE_BLOCK_ROLES)
    reason = _reason(reason)
    lookup_hash, public_id = await _phone_hash(session, user_public_id)
    lifted = (
        await session.execute(
            update(BlockedPhone)
            .where(BlockedPhone.phone_lookup_hash == lookup_hash, BlockedPhone.lifted_at.is_(None))
            .values(lifted_at=func.now(), lifted_by=staff.staff_id, lift_reason=reason)
            .returning(BlockedPhone.id)
        )
    ).scalar_one_or_none()
    if lifted is None:
        return False
    await record_audit(
        session,
        actor=staff.actor,
        action="phone.block_lifted",
        resource_type="user",
        resource_id=public_id,
        reason=reason,
    )
    return True
