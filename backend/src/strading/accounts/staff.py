"""Staff account actions on consumer accounts (PDF §35; owner D-043, D-076 items 2 and 3, D-080
item 1; SECURITY_MODEL §4; engineering D-087). SUPER_ADMIN only today.

* **Freeze / unfreeze**: an ``ADMIN_DECISION`` restriction through ``accounts.status`` (the
  account is ``FROZEN`` while any restriction remains; financial actions stop, sign-in, history,
  rewards, commission and help stay; D-076 item 3).
* **Block / unblock**: the admin's own ``BLOCKED`` status, always reversible: unblocking returns
  the account to ``ACTIVE``, or to ``FROZEN`` while a restriction still applies. There is no
  permanent restriction (D-076 item 2).
* **Rename** (D-043): users never change their username; staff may, with a reason, through the
  same format, case-insensitive uniqueness and impersonation checks as sign-up.
* **Reveal phone** (SECURITY_MODEL §4): the full number is decrypted only through this explicit,
  audited action (the caller checked step-up); lists show the last four digits only.

Every action writes an audit entry with the reason; status changes also write their status
event (``core.change_user_status``) and run the P7/P8 hooks.
"""

from __future__ import annotations

import re
import uuid
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.accounts import status as account_status
from strading.audit.writer import record_audit
from strading.auth.phone import PhoneVault
from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, require_staff_role
from strading.auth.usernames import is_reserved, reserved_usernames
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id
from strading.db.models.identity import User

USERNAME: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,29}$")  # D-043


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


async def _user(session: AsyncSession, user_public_id: str) -> User:
    try:
        public_id = normalize_public_id(user_public_id, expected_prefix="USR")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    user = (
        await session.execute(select(User).where(User.public_id == public_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return user


async def freeze_account(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> bool:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    user = await _user(session, user_public_id)
    return await account_status.restrict(
        session,
        user_id=user.id,
        source="ADMIN_DECISION",
        case_type=None,
        case_id=None,
        reason=_reason(reason),
        actor=staff.actor,
    )


async def unfreeze_account(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> bool:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    user = await _user(session, user_public_id)
    return await account_status.lift(
        session, user_id=user.id, source="ADMIN_DECISION", reason=_reason(reason), actor=staff.actor
    )


async def block_account(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> bool:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    user = await _user(session, user_public_id)
    change = await account_status.change_status(
        session,
        user_id=user.id,
        to_status="BLOCKED",
        reason_code="ADMIN_BLOCK",
        reason=_reason(reason),
        actor=staff.actor,
    )
    return change is not None


async def unblock_account(
    session: AsyncSession, principal: object, *, user_public_id: str, reason: str
) -> str:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    user = await _user(session, user_public_id)
    if user.status != "BLOCKED":
        raise AppError(ErrorCode.CONFLICT_STATE, "The account is not blocked.")
    target = "FROZEN" if await account_status.active_restrictions(session, user.id) else "ACTIVE"
    await account_status.change_status(
        session,
        user_id=user.id,
        to_status=target,
        reason_code="ADMIN_UNBLOCK",
        reason=_reason(reason),
        actor=staff.actor,
    )
    return target


async def rename_username(
    session: AsyncSession,
    principal: object,
    *,
    user_public_id: str,
    new_username: str,
    reason: str,
) -> str:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = _reason(reason)
    if not USERNAME.fullmatch(new_username) or is_reserved(
        new_username, await reserved_usernames(session)
    ):
        raise AppError(ErrorCode.USERNAME_UNAVAILABLE)
    user = await _user(session, user_public_id)
    old = user.username
    try:
        async with session.begin_nested():
            await session.execute(
                update(User).where(User.id == user.id).values(username=new_username)
            )
    except IntegrityError:
        raise AppError(ErrorCode.USERNAME_UNAVAILABLE) from None
    await record_audit(
        session,
        actor=staff.actor,
        action="user.username_renamed",
        resource_type="user",
        resource_id=user.public_id,
        before={"username": old},
        after={"username": new_username},
        reason=reason,
    )
    return new_username


async def reveal_phone(
    session: AsyncSession,
    principal: StaffPrincipal,
    vault: PhoneVault,
    *,
    user_id: uuid.UUID,
    reason: str,
) -> str:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = _reason(reason)
    user = (await session.execute(select(User).where(User.id == user_id))).scalar_one()
    phone = vault.reveal(user.phone_encrypted, user.phone_key_version)
    await record_audit(
        session,
        actor=staff.actor,
        action="user.phone_revealed",
        resource_type="user",
        resource_id=user.public_id,
        reason=reason,
    )
    return phone
