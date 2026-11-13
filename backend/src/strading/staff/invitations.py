"""ADMIN recruitment by invitation and Super Admin approval (D-012 approved by the owner in
D-083 item 1; engineering D-087).

1. The Super Admin (step-up) creates an invitation naming the invitee's Gmail and phone, with a
   reason and an expiry (at most 7 days). The one-time invitation token is shown once, to pass
   to the invitee outside STrading (no email is sent; D-082 item 4).
2. The invitee proves the invited phone and Gmail, enrols an authenticator and sets their own
   username and password; the Super Admin never sees the password (D-012 item 2).
3. The account stays ``PENDING_APPROVAL`` until the Super Admin checks the staff ID ("UID") the
   invitee reports and approves it (``staff.accounts``). **An approved ADMIN has zero
   permissions** until the owner delegates some later (D-080 item 1, D-083 item 1).

The owner's instruction for P10 is to build this and invite nobody yet: nothing here runs on its
own. Every step is audited.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.firebase import GMAIL_DOMAINS
from strading.auth.staff import SUPER_ADMIN_ONLY, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, normalize_public_id, uuid7
from strading.db.models.staff import AdminAuthFlow, AdminInvitation, AdminUser
from strading.staff import flows
from strading.staff.auth import (
    NewAccount,
    checked_password_hash,
    checked_username,
    create_account,
    flow_totp_step,
)
from strading.staff.crypto import new_token, token_hash
from strading.staff.flows import FlowState
from strading.staff.records import clean_reason, normalized_phone, record_event
from strading.staff.services import StaffServices

MAX_INVITATION_HOURS: Final = 7 * 24


@dataclass(frozen=True, slots=True)
class IssuedInvitation:
    public_id: str
    token: str
    expires_at: datetime


def checked_gmail(email: str) -> str:
    email = email.strip().lower()
    local, _, domain = email.partition("@")
    if not local or len(email) > 254 or domain not in GMAIL_DOMAINS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An invitation names a Gmail address.")
    return email


async def create_invitation(
    session: AsyncSession,
    services: StaffServices,
    principal: object,
    *,
    email: str,
    phone: str,
    expires_in_hours: int,
    reason: str,
) -> IssuedInvitation:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = clean_reason(reason)
    if not 1 <= expires_in_hours <= MAX_INVITATION_HOURS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "An invitation lasts 1 hour to 7 days.")
    email = checked_gmail(email)
    e164 = normalized_phone(phone, services.settings)
    lookup = services.vault.lookup_hash(e164)
    now = services.clock()
    taken = (
        await session.execute(
            select(AdminUser.id).where(
                (AdminUser.phone_lookup_hash == lookup)
                | (AdminUser.primary_email == email)
                | (AdminUser.secondary_email == email)
            )
        )
    ).first()
    open_invite = (
        await session.execute(
            select(AdminInvitation.id).where(
                (AdminInvitation.email == email) | (AdminInvitation.phone_lookup_hash == lookup),
                AdminInvitation.accepted_at.is_(None),
                AdminInvitation.revoked_at.is_(None),
                AdminInvitation.expires_at > now,
            )
        )
    ).first()
    if taken is not None or open_invite is not None:
        raise AppError(
            ErrorCode.CONFLICT_STATE, "This person already has an account or invitation."
        )
    token = new_token()
    public_id = new_public_id("INV")
    expires = now + timedelta(hours=expires_in_hours)
    await session.execute(
        pg_insert(AdminInvitation).values(
            id=uuid7(),
            public_id=public_id,
            role="ADMIN",
            email=email,
            phone_lookup_hash=lookup,
            phone_last4=e164[-4:],
            token_hash=token_hash(token),
            created_by=staff.staff_id,
            reason=reason,
            created_at=now,
            expires_at=expires,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="admin.invitation_created",
        resource_type="admin_invitation",
        resource_id=public_id,
        after={"role": "ADMIN", "expires_at": expires.isoformat()},
        reason=reason,
    )
    return IssuedInvitation(public_id, token, expires)


async def revoke_invitation(
    session: AsyncSession,
    services: StaffServices,
    principal: object,
    *,
    invitation_public_id: str,
    reason: str,
) -> None:
    staff = require_staff_role(principal, SUPER_ADMIN_ONLY)
    reason = clean_reason(reason)
    try:
        public_id = normalize_public_id(invitation_public_id, expected_prefix="INV")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    invitation = (
        await session.execute(
            select(AdminInvitation).where(AdminInvitation.public_id == public_id).with_for_update()
        )
    ).scalar_one_or_none()
    if invitation is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if invitation.accepted_at is not None or invitation.revoked_at is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "This invitation has already ended.")
    await session.execute(
        update(AdminInvitation)
        .where(AdminInvitation.id == invitation.id)
        .values(revoked_at=services.clock(), revoked_by=staff.staff_id, revoke_reason=reason)
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="admin.invitation_revoked",
        resource_type="admin_invitation",
        resource_id=public_id,
        reason=reason,
    )


async def start_acceptance(
    session: AsyncSession, services: StaffServices, invitation_token: str
) -> tuple[str, FlowState]:
    invitation = (
        await session.execute(
            select(AdminInvitation)
            .where(AdminInvitation.token_hash == token_hash(invitation_token[:128]))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= services.clock()
    ):
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    return await flows.create_flow(
        session, services, purpose="INVITATION", invitation_id=invitation.id
    )


async def complete_acceptance(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    username: str,
    password: str,
    totp_code: str,
) -> NewAccount:
    flows.require_complete(flow)
    invitation = (
        await session.execute(
            select(AdminInvitation)
            .where(AdminInvitation.id == flow.invitation_id)
            .with_for_update()
        )
    ).scalar_one()
    now = services.clock()
    if (
        invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= now
    ):
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    step = flow_totp_step(services, flow, totp_code)
    username = checked_username(username)
    password_hash = await checked_password_hash(password, username=username)
    account = await create_account(
        session,
        services,
        flow,
        role="ADMIN",
        username=username,
        password_hash=password_hash,
        totp_step=step,
        invitation_id=invitation.id,
    )
    await session.execute(
        update(AdminInvitation)
        .where(AdminInvitation.id == invitation.id)
        .values(accepted_at=now, admin_user_id=account.admin_user_id)
    )
    actor = Actor("ADMIN", account.staff_public_id)
    await record_event(
        session,
        admin_user_id=account.admin_user_id,
        event_type="CREATED",
        actor=actor,
        reason=f"Accepted invitation {invitation.public_id}; awaiting Super Admin approval",
    )
    await record_audit(
        session,
        actor=actor,
        action="admin.invitation_accepted",
        resource_type="admin_user",
        resource_id=account.staff_public_id,
        after={"role": "ADMIN", "status": "PENDING_APPROVAL", "invitation": invitation.public_id},
    )
    return account


async def list_invitations(
    session: AsyncSession, principal: object, *, limit: int = 50
) -> list[AdminInvitation]:
    require_staff_role(principal, SUPER_ADMIN_ONLY)
    return list(
        (
            await session.execute(
                select(AdminInvitation).order_by(AdminInvitation.created_at.desc()).limit(limit)
            )
        ).scalars()
    )
