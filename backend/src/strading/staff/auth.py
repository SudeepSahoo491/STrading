"""Super Admin bootstrap, staff sign-in, step-up, logout and password change (owner D-011 as
approved by D-082, D-083 item 3; engineering D-087).

* **Bootstrap (D-082 item 7).** A deliberate operator action (``python -m
  strading.tools.admin_bootstrap_token``) creates a one-time token: only its hash is stored, it
  expires within hours and is spent the moment a bootstrap starts, so a replay always fails.
  The first-run setup then proves the phone, the primary and secondary Gmail accounts and an
  authenticator, and sets the username and password. Once the Super Admin exists, bootstrap is
  disabled for good: the endpoint answers ``404`` and the database allows exactly one
  ``SUPER_ADMIN`` (rows are never deleted).
* **Sign-in (D-082 item 2).** Username and password → phone OTP → primary Gmail → authenticator
  code, then a web session. A wrong password, an unknown username and a non-active account get
  the same answer after the same work, and every sign-in, successful or failed, is audited (§67).
* **Step-up** re-checks the password and a fresh authenticator code; it lasts 5 minutes.
* **Password change** needs a fresh step-up, revokes every other session of the account, and
  alerts every channel (D-082 item 5). A change made from the Android app also ends that app's
  own session, so a fresh sign-in follows (owner, D-105).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, uuid7
from strading.db.models.staff import (
    AdminAuthFlow,
    AdminBootstrapToken,
    AdminSession,
    AdminTotpFactor,
    AdminUser,
)
from strading.staff import android, flows
from strading.staff.crypto import (
    SECRET_KEY_VERSION,
    PasswordPolicyError,
    hash_password,
    new_token,
    token_hash,
    validate_new_password,
    verify_password,
    verify_totp,
)
from strading.staff.flows import FlowRefused, FlowState
from strading.staff.records import record_event, send_alerts, super_admin_exists
from strading.staff.services import StaffServices
from strading.staff.sessions import (
    IssuedSession,
    StaffContext,
    create_session,
    record_step_up,
    revoke_all_sessions,
    revoke_session,
)

USERNAME_PATTERN: Final = r"^[A-Za-z][A-Za-z0-9_]{3,31}$"
BOOTSTRAP_TOKEN_MAX_TTL: Final = timedelta(hours=24)
_AUTH_ACTOR: Final = Actor.system("admin-auth")


class SignInRefused(Exception):  # noqa: N818 - a refusal, not a programming error
    """Wrong credentials or a non-active account (one generic answer for every case)."""

    def __init__(self, staff_public_id: str | None) -> None:
        super().__init__("sign-in refused")
        self.staff_public_id = staff_public_id


class StepUpRefused(Exception):  # noqa: N818
    """The password or the authenticator code was wrong."""


class ActionPasswordMissing(Exception):  # noqa: N818
    """No action password is set yet (D-121): it must be set before the first verification."""


@dataclass(frozen=True, slots=True)
class NewAccount:
    admin_user_id: uuid.UUID
    staff_public_id: str
    username: str


# ---- shared checks -------------------------------------------------------------------------
def checked_username(username: str) -> str:
    import re  # noqa: PLC0415 - small, local

    if not re.fullmatch(USERNAME_PATTERN, username):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "A staff username has 4 to 32 letters, digits or underscores and starts with a letter.",
        )
    return username


async def checked_password_hash(password: str, *, username: str) -> str:
    try:
        validate_new_password(password, username=username)
    except PasswordPolicyError as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, str(exc)) from None
    return await hash_password(password)


async def check_account_totp(
    session: AsyncSession, services: StaffServices, admin_user_id: uuid.UUID, code: str
) -> bool:
    """Accept a fresh code from the account's active authenticator (never the same step twice)."""
    factor = (
        await session.execute(
            select(AdminTotpFactor)
            .where(
                AdminTotpFactor.admin_user_id == admin_user_id, AdminTotpFactor.status == "ACTIVE"
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if factor is None:
        return False
    secret = services.secrets.open(factor.secret_encrypted, factor.key_version)
    step = verify_totp(secret, code, now=services.clock(), last_used_step=factor.last_used_step)
    if step is None:
        return False
    await session.execute(
        update(AdminTotpFactor).where(AdminTotpFactor.id == factor.id).values(last_used_step=step)
    )
    return True


def flow_totp_step(services: StaffServices, flow: AdminAuthFlow, code: str) -> int:
    """Confirm the first code of a newly enrolled authenticator (bootstrap, invitation,
    recovery). Returns the accepted step, or refuses the flow step."""
    if flow.totp_secret_encrypted is None or flow.totp_key_version is None:
        raise FlowRefused
    secret = services.secrets.open(flow.totp_secret_encrypted, flow.totp_key_version)
    step = verify_totp(secret, code, now=services.clock(), last_used_step=0)
    if step is None:
        raise FlowRefused
    return step


async def create_account(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    role: str,
    username: str,
    password_hash: str,
    totp_step: int,
    invitation_id: uuid.UUID | None,
) -> NewAccount:
    """The staff account and its first authenticator, from a completed bootstrap or invitation."""
    now = services.clock()
    account_id = uuid7()
    public_id = new_public_id("STF")
    values: dict[str, object] = {
        "id": account_id,
        "public_id": public_id,
        "username": username,
        "role": role,
        "status": "ACTIVE" if role == "SUPER_ADMIN" else "PENDING_APPROVAL",
        "password_hash": password_hash,
        "password_changed_at": now,
        "phone_encrypted": flow.phone_encrypted,
        "phone_key_version": flow.phone_key_version,
        "phone_lookup_hash": flow.phone_lookup_hash,
        "phone_hmac_key_version": flow.phone_hmac_key_version,
        "phone_last4": flow.phone_last4,
        "primary_google_subject": flow.primary_google_subject,
        "primary_email": flow.primary_email,
        "secondary_google_subject": flow.secondary_google_subject,
        "secondary_email": flow.secondary_email,
        "invitation_id": invitation_id,
    }
    try:
        async with session.begin_nested():
            await session.execute(pg_insert(AdminUser).values(**values))
    except IntegrityError:
        # The username is taken, or (bootstrap) a Super Admin already exists.
        raise AppError(
            ErrorCode.CONFLICT_STATE, "This username or account is not available."
        ) from None
    await session.execute(
        pg_insert(AdminTotpFactor).values(
            id=uuid7(),
            admin_user_id=account_id,
            secret_encrypted=flow.totp_secret_encrypted,
            key_version=flow.totp_key_version or SECRET_KEY_VERSION,
            status="ACTIVE",
            last_used_step=totp_step,
        )
    )
    await flows.consume(session, flow, now=now)
    return NewAccount(account_id, public_id, username)


# ---- bootstrap -------------------------------------------------------------------------------
async def issue_bootstrap_token(
    session: AsyncSession, *, now: datetime, ttl: timedelta = timedelta(hours=2)
) -> str:
    """The operator's one-time token (shown once; only its hash is stored)."""
    if ttl <= timedelta(0) or ttl > BOOTSTRAP_TOKEN_MAX_TTL:
        raise ValueError("A bootstrap token lives at most 24 hours.")
    if await super_admin_exists(session):
        raise RuntimeError("The Super Admin already exists; bootstrap is disabled.")
    token = new_token()
    await session.execute(
        pg_insert(AdminBootstrapToken).values(
            id=uuid7(), token_hash=token_hash(token), created_at=now, expires_at=now + ttl
        )
    )
    await record_audit(
        session,
        actor=Actor.system("operator"),
        action="admin.bootstrap_token_issued",
        resource_type="admin_bootstrap",
        after={"expires_at": (now + ttl).isoformat()},
    )
    return token


async def start_bootstrap(
    session: AsyncSession, services: StaffServices, bootstrap_token: str
) -> tuple[str, FlowState]:
    if await super_admin_exists(session):
        raise AppError(ErrorCode.NOT_FOUND)  # permanently disabled after the first run
    now = services.clock()
    row = (
        await session.execute(
            select(AdminBootstrapToken)
            .where(AdminBootstrapToken.token_hash == token_hash(bootstrap_token[:128]))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    # Spent now: a replayed token fails even if this bootstrap is never finished.
    await session.execute(
        update(AdminBootstrapToken).where(AdminBootstrapToken.id == row.id).values(used_at=now)
    )
    flow_token, state = await flows.create_flow(
        session, services, purpose="BOOTSTRAP", bootstrap_token_id=row.id
    )
    await record_audit(
        session,
        actor=_AUTH_ACTOR,
        action="admin.bootstrap_started",
        resource_type="admin_bootstrap",
    )
    return flow_token, state


async def complete_bootstrap(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    username: str,
    password: str,
    totp_code: str,
) -> NewAccount:
    flows.require_complete(flow)
    if await super_admin_exists(session):
        raise AppError(ErrorCode.NOT_FOUND)
    step = flow_totp_step(services, flow, totp_code)
    username = checked_username(username)
    password_hash = await checked_password_hash(password, username=username)
    account = await create_account(
        session,
        services,
        flow,
        role="SUPER_ADMIN",
        username=username,
        password_hash=password_hash,
        totp_step=step,
        invitation_id=None,
    )
    actor = Actor("ADMIN", account.staff_public_id)
    await record_event(
        session,
        admin_user_id=account.admin_user_id,
        event_type="CREATED",
        actor=actor,
        reason="Super Admin bootstrap (D-082 item 7)",
    )
    await record_audit(
        session,
        actor=actor,
        action="admin.bootstrap_completed",
        resource_type="admin_user",
        resource_id=account.staff_public_id,
        after={"role": "SUPER_ADMIN"},
    )
    return account


# ---- sign-in ---------------------------------------------------------------------------------
async def start_login(
    session: AsyncSession, services: StaffServices, *, username: str, password: str
) -> tuple[str, FlowState]:
    user = (
        await session.execute(select(AdminUser).where(AdminUser.username == username[:64]))
    ).scalar_one_or_none()
    password_ok = await verify_password(None if user is None else user.password_hash, password)
    if user is None or not password_ok or user.status != "ACTIVE":
        raise SignInRefused(None if user is None else user.public_id)
    return await flows.create_flow(
        session, services, purpose="LOGIN", admin_user_id=user.id, completed=("PASSWORD",)
    )


async def record_sign_in_failure(
    session: AsyncSession, *, staff_public_id: str | None, stage: str
) -> None:
    await record_audit(
        session,
        actor=_AUTH_ACTOR,
        action="admin.login_failed",
        resource_type="admin_user",
        resource_id=staff_public_id or "unknown",
        after={"stage": stage},
    )


async def complete_login(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    totp_code: str,
    user_agent: str | None,
) -> tuple[IssuedSession, AdminUser]:
    flows.require_complete(flow)
    user = (
        await session.execute(select(AdminUser).where(AdminUser.id == flow.admin_user_id))
    ).scalar_one()
    if user.status != "ACTIVE" or not await check_account_totp(
        session, services, user.id, totp_code
    ):
        raise FlowRefused
    issued = await create_session(session, services, admin_user_id=user.id, user_agent=user_agent)
    await flows.consume(session, flow, now=services.clock())
    await record_audit(
        session,
        actor=Actor("ADMIN", user.public_id),
        action="admin.login",
        resource_type="admin_session",
        resource_id=issued.session_public_id,
        after={"client_type": "WEB", "expires_at": issued.absolute_expires_at.isoformat()},
    )
    await send_alerts(
        session, admin_user_id=user.id, alert_type="NEW_SIGN_IN", channels=("ADMIN_PANEL",)
    )
    return issued, user


async def complete_android_login(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    flow_token: str,
    totp_code: str,
    public_key: str,
    key_proof: str,
    security_level: android.SecurityLevel,
    user_agent: str | None,
) -> tuple[android.IssuedTokens, AdminUser]:
    """The same D-082 sign-in as the web; the app is for the Super Admin alone (D-083 item 4)."""
    flows.require_complete(flow)
    user = (
        await session.execute(select(AdminUser).where(AdminUser.id == flow.admin_user_id))
    ).scalar_one()
    if user.status != "ACTIVE" or user.role != "SUPER_ADMIN":
        raise FlowRefused
    try:
        device = await android.register_device(
            session,
            services,
            admin_user_id=user.id,
            flow_token=flow_token,
            public_key_b64=public_key,
            proof_b64=key_proof,
            security_level=security_level,
        )
    except android.DeviceProofRefused:
        raise FlowRefused from None
    if not await check_account_totp(session, services, user.id, totp_code):
        raise FlowRefused
    issued = await android.create_android_session(
        session, services, admin_user_id=user.id, device=device, user_agent=user_agent
    )
    await flows.consume(session, flow, now=services.clock())
    await record_audit(
        session,
        actor=Actor("ADMIN", user.public_id),
        action="admin.login",
        resource_type="admin_session",
        resource_id=issued.session_public_id,
        after={
            "client_type": "ANDROID",
            "device": issued.device_public_id,
            "expires_at": issued.absolute_expires_at.isoformat(),
        },
    )
    await send_alerts(
        session, admin_user_id=user.id, alert_type="NEW_SIGN_IN", channels=("ADMIN_PANEL",)
    )
    return issued, user


# ---- step-up, logout, password, sessions ----------------------------------------------------
async def step_up(
    session: AsyncSession,
    services: StaffServices,
    context: StaffContext,
    *,
    action_password: str,
    totp_code: str,
) -> datetime:
    """D-121: the separate action password and a fresh authenticator code."""
    user = (
        await session.execute(
            select(AdminUser).where(AdminUser.id == context.admin_user_id).with_for_update()
        )
    ).scalar_one()
    if user.action_password_hash is None:
        raise ActionPasswordMissing
    password_ok = await verify_password(user.action_password_hash, action_password)
    if not password_ok or not await check_account_totp(session, services, user.id, totp_code):
        raise StepUpRefused
    now = services.clock()
    await record_step_up(session, context.session_id, now=now)
    await record_audit(
        session,
        actor=context.actor,
        action="admin.step_up",
        resource_type="admin_session",
        resource_id=context.session_public_id,
    )
    return now


async def set_action_password(
    session: AsyncSession,
    services: StaffServices,
    context: StaffContext,
    *,
    password: str,
    totp_code: str,
    action_password: str,
) -> None:
    """Set or change the action password (D-121): proven by the sign-in password and a fresh
    authenticator code, and never equal to the sign-in password."""
    user = (
        await session.execute(
            select(AdminUser).where(AdminUser.id == context.admin_user_id).with_for_update()
        )
    ).scalar_one()
    password_ok = await verify_password(user.password_hash, password)
    if not password_ok or not await check_account_totp(session, services, user.id, totp_code):
        raise StepUpRefused
    if await verify_password(user.password_hash, action_password):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "The action password must be different from your sign-in password.",
        )
    action_hash = await checked_password_hash(action_password, username=context.username)
    now = services.clock()
    first = user.action_password_hash is None
    await session.execute(
        update(AdminUser)
        .where(AdminUser.id == user.id)
        .values(action_password_hash=action_hash, action_password_changed_at=now, updated_at=now)
    )
    await record_event(
        session,
        admin_user_id=user.id,
        event_type="ACTION_PASSWORD_SET",
        actor=context.actor,
        reason="Action password set" if first else "Action password changed",
    )
    await record_audit(
        session,
        actor=context.actor,
        action="admin.action_password_set",
        resource_type="admin_user",
        resource_id=context.staff_public_id,
        after={"first": first},
    )
    await send_alerts(session, admin_user_id=user.id, alert_type="ACTION_PASSWORD_SET")


async def has_action_password(session: AsyncSession, admin_user_id: uuid.UUID) -> bool:
    value = (
        await session.execute(
            select(AdminUser.action_password_hash).where(AdminUser.id == admin_user_id)
        )
    ).scalar_one()
    return value is not None


async def record_step_up_failure(session: AsyncSession, context: StaffContext) -> None:
    await record_audit(
        session,
        actor=context.actor,
        action="admin.step_up_failed",
        resource_type="admin_session",
        resource_id=context.session_public_id,
    )


async def logout(session: AsyncSession, services: StaffServices, context: StaffContext) -> None:
    await revoke_session(session, context.session_id, reason="LOGOUT", now=services.clock())
    await record_audit(
        session,
        actor=context.actor,
        action="admin.logout",
        resource_type="admin_session",
        resource_id=context.session_public_id,
    )


async def change_password(
    session: AsyncSession,
    services: StaffServices,
    context: StaffContext,
    *,
    new_password: str,
) -> int:
    """Set a new password (the caller checked the fresh step-up). Returns the number of other
    sessions revoked."""
    now = services.clock()
    action_hash = (
        await session.execute(
            select(AdminUser.action_password_hash).where(AdminUser.id == context.admin_user_id)
        )
    ).scalar_one()
    if action_hash is not None and await verify_password(action_hash, new_password):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "The sign-in password must be different from your action password.",
        )
    password_hash = await checked_password_hash(new_password, username=context.username)
    await session.execute(
        update(AdminUser)
        .where(AdminUser.id == context.admin_user_id)
        .values(password_hash=password_hash, password_changed_at=now, updated_at=now)
    )
    revoked = await revoke_all_sessions(
        session,
        context.admin_user_id,
        reason="PASSWORD_CHANGED",
        now=now,
        keep=None if context.client_type == "ANDROID" else context.session_id,
    )
    await record_event(
        session,
        admin_user_id=context.admin_user_id,
        event_type="PASSWORD_CHANGED",
        actor=context.actor,
        reason="Password changed after step-up (D-082 item 5)",
    )
    await record_audit(
        session,
        actor=context.actor,
        action="admin.password_changed",
        resource_type="admin_user",
        resource_id=context.staff_public_id,
        after={"other_sessions_revoked": revoked},
    )
    await send_alerts(session, admin_user_id=context.admin_user_id, alert_type="PASSWORD_CHANGED")
    return revoked


async def revoke_every_session(
    session: AsyncSession, services: StaffServices, context: StaffContext
) -> int:
    """End every session of the account, the current one included."""
    revoked = await revoke_all_sessions(
        session, context.admin_user_id, reason="REVOKE_ALL", now=services.clock()
    )
    await record_event(
        session,
        admin_user_id=context.admin_user_id,
        event_type="SESSIONS_REVOKED",
        actor=context.actor,
        reason="Every session revoked by the account holder",
    )
    await record_audit(
        session,
        actor=context.actor,
        action="admin.sessions_revoked",
        resource_type="admin_user",
        resource_id=context.staff_public_id,
        after={"revoked": revoked},
    )
    return revoked


async def my_sessions(session: AsyncSession, context: StaffContext) -> list[AdminSession]:
    return list(
        (
            await session.execute(
                select(AdminSession)
                .where(AdminSession.admin_user_id == context.admin_user_id)
                .order_by(AdminSession.created_at.desc())
                .limit(50)
            )
        ).scalars()
    )
