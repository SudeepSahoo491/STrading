"""Super Admin recovery and security-factor changes (owner D-082 items 3, 5 and 6; engineering
D-087).

Forgot password, forgot username, a new phone, a new primary or secondary Gmail, and a lost
authenticator all go through one path:

1. **Prove the factors**: phone OTP (which identifies the profile, so a forgotten username
   is no obstacle), then the primary **and** the secondary Gmail (D-082 item 6). **Forgot
   password and forgot username (owner, D-120)** take one of two ways instead: the phone OTP,
   or one trusted Gmail, each followed by the current authenticator code.
2. **Prove the new value** where there is one: the new phone (OTP), the new Gmail (Google
   sign-in) or a new authenticator (enrolment and its first code); a new password must meet the
   policy and is stored only as an Argon2id hash.
3. **Request**: the change is recorded as ``PENDING`` and takes effect no earlier than **24
   hours** later (the database refuses a shorter wait). Alerts go to the phone, both Gmail
   accounts and the admin panel at once; any signed-in session of the account may cancel it
   (step-up). Completion needs the one-time completion token returned to the requester, within
   72 hours after the wait.
4. **Complete**: the change is applied, every session of the account is revoked, the alerts go
   out again, and everything is audited.

Only the Super Admin profile has the two Gmail accounts recovery needs; an ADMIN who loses
access is suspended and invited again by the Super Admin.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import new_public_id, normalize_public_id, uuid7
from strading.db.models.staff import (
    AdminAuthFlow,
    AdminRecoveryRequest,
    AdminTotpFactor,
    AdminUser,
)
from strading.staff import android, flows
from strading.staff.auth import checked_password_hash, flow_totp_step
from strading.staff.crypto import new_token, token_hash, tokens_match
from strading.staff.flows import FlowState
from strading.staff.records import clean_reason, record_event, send_alerts
from strading.staff.services import StaffServices
from strading.staff.sessions import StaffContext, revoke_all_sessions

Operation = Literal[
    "RESET_PASSWORD",
    "RECOVER_USERNAME",
    "CHANGE_PHONE",
    "CHANGE_PRIMARY_GMAIL",
    "CHANGE_SECONDARY_GMAIL",
    "RESET_AUTHENTICATOR",
]
# D-082 item 3 (owner value): the waiting period. The database refuses anything shorter.
COOLING_OFF: Final = timedelta(hours=24)
COMPLETION_WINDOW: Final = timedelta(hours=72)
_EVENTS: Final[dict[str, str]] = {
    "RESET_PASSWORD": "PASSWORD_CHANGED",  # nosec B105 - an event name, not a secret
    "RECOVER_USERNAME": "USERNAME_RECOVERED",
    "CHANGE_PHONE": "PHONE_CHANGED",
    "CHANGE_PRIMARY_GMAIL": "PRIMARY_GMAIL_CHANGED",
    "CHANGE_SECONDARY_GMAIL": "SECONDARY_GMAIL_CHANGED",
    "RESET_AUTHENTICATOR": "AUTHENTICATOR_RESET",
}
_ACTOR: Final = Actor.system("admin-recovery")


@dataclass(frozen=True, slots=True)
class RecoveryRequested:
    public_id: str
    operation: str
    effective_at: datetime
    complete_before: datetime
    completion_token: str


@dataclass(frozen=True, slots=True)
class RecoveryCompleted:
    public_id: str
    operation: str
    username: str | None  # only for RECOVER_USERNAME
    sessions_revoked: int


async def start_recovery(
    session: AsyncSession,
    services: StaffServices,
    operation: Operation,
    method: flows.RecoveryMethod | None = None,
) -> tuple[str, FlowState]:
    """``method`` (D-120) chooses the phone or a trusted Gmail, each with the authenticator, for
    forgot password and forgot username. Without it, every operation proves the phone and both
    Gmail accounts (D-082)."""
    if method is not None and operation not in flows.METHOD_OPERATIONS:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "Choose a way only for a forgotten password or username.",
        )
    flow_token, state = await flows.create_flow(
        session,
        services,
        purpose="RECOVERY",
        recovery_operation=operation,
        recovery_method=method,
    )
    await record_audit(
        session,
        actor=_ACTOR,
        action="admin.recovery_started",
        resource_type="admin_recovery",
        after={"operation": operation, "method": method or "ALL_FACTORS"},
    )
    return flow_token, state


async def request_recovery(
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    *,
    new_password: str | None,
    totp_code: str | None,
) -> RecoveryRequested:
    flows.require_complete(flow)
    operation = flow.recovery_operation or ""
    account = (
        await session.execute(
            select(AdminUser).where(AdminUser.id == flow.admin_user_id).with_for_update()
        )
    ).scalar_one()
    # A closed window ends the old request, so a completion token lost with a phone can never
    # block recovery for good (owner, D-105 item 8).
    await session.execute(
        update(AdminRecoveryRequest)
        .where(
            AdminRecoveryRequest.admin_user_id == account.id,
            AdminRecoveryRequest.status == "PENDING",
            AdminRecoveryRequest.complete_before <= services.clock(),
        )
        .values(status="EXPIRED")
    )
    pending = (
        await session.execute(
            select(AdminRecoveryRequest.id).where(
                AdminRecoveryRequest.admin_user_id == account.id,
                AdminRecoveryRequest.status == "PENDING",
            )
        )
    ).first()
    if pending is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "A recovery request is already pending.")
    values: dict[str, object] = {}
    if operation == "RESET_PASSWORD":
        if not new_password:
            raise AppError(ErrorCode.VALIDATION_ERROR, "A new password is required.")
        values["new_password_hash"] = await checked_password_hash(
            new_password, username=account.username
        )
    elif operation == "CHANGE_PHONE":
        values.update(
            new_phone_encrypted=flow.phone_encrypted,
            new_phone_key_version=flow.phone_key_version,
            new_phone_lookup_hash=flow.phone_lookup_hash,
            new_phone_hmac_key_version=flow.phone_hmac_key_version,
            new_phone_last4=flow.phone_last4,
        )
    elif operation in {"CHANGE_PRIMARY_GMAIL", "CHANGE_SECONDARY_GMAIL"}:
        values.update(new_google_subject=flow.new_google_subject, new_email=flow.new_email)
    elif operation == "RESET_AUTHENTICATOR":
        flow_totp_step(services, flow, totp_code or "")
        values.update(
            new_totp_encrypted=flow.totp_secret_encrypted,
            new_totp_key_version=flow.totp_key_version,
        )
    now = services.clock()
    request_id = uuid7()
    public_id = new_public_id("ARC")
    completion = new_token()
    effective = now + COOLING_OFF
    complete_before = effective + COMPLETION_WINDOW
    await session.execute(
        pg_insert(AdminRecoveryRequest).values(
            id=request_id,
            public_id=public_id,
            admin_user_id=account.id,
            operation=operation,
            status="PENDING",
            requested_at=now,
            effective_at=effective,
            complete_before=complete_before,
            completion_token_hash=token_hash(completion),
            **values,
        )
    )
    await flows.consume(session, flow, now=now)
    await send_alerts(
        session,
        admin_user_id=account.id,
        alert_type="RECOVERY_REQUESTED",
        recovery_request_id=request_id,
    )
    await record_audit(
        session,
        actor=_ACTOR,
        action="admin.recovery_requested",
        resource_type="admin_recovery",
        resource_id=public_id,
        after={
            "operation": operation,
            "staff": account.public_id,
            "effective_at": effective.isoformat(),
        },
    )
    return RecoveryRequested(public_id, operation, effective, complete_before, completion)


async def _request(session: AsyncSession, public_id: str) -> AdminRecoveryRequest:
    try:
        normalized = normalize_public_id(public_id, expected_prefix="ARC")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    request = (
        await session.execute(
            select(AdminRecoveryRequest)
            .where(AdminRecoveryRequest.public_id == normalized)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if request is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return request


async def complete_recovery(
    session: AsyncSession, services: StaffServices, *, public_id: str, completion_token: str
) -> RecoveryCompleted:
    request = await _request(session, public_id)
    now = services.clock()
    if request.status != "PENDING" or not tokens_match(
        completion_token[:128], request.completion_token_hash
    ):
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    if now < request.effective_at:
        raise AppError(ErrorCode.CONFLICT_STATE, "The 24-hour waiting period has not ended yet.")
    if now >= request.complete_before:
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    account = (
        await session.execute(
            select(AdminUser).where(AdminUser.id == request.admin_user_id).with_for_update()
        )
    ).scalar_one()
    changes: dict[str, object] = {}
    if request.operation == "RESET_PASSWORD":
        changes = {"password_hash": request.new_password_hash, "password_changed_at": now}
    elif request.operation == "CHANGE_PHONE":
        changes = {
            "phone_encrypted": request.new_phone_encrypted,
            "phone_key_version": request.new_phone_key_version,
            "phone_lookup_hash": request.new_phone_lookup_hash,
            "phone_hmac_key_version": request.new_phone_hmac_key_version,
            "phone_last4": request.new_phone_last4,
        }
    elif request.operation == "CHANGE_PRIMARY_GMAIL":
        changes = {
            "primary_google_subject": request.new_google_subject,
            "primary_email": request.new_email,
        }
    elif request.operation == "CHANGE_SECONDARY_GMAIL":
        changes = {
            "secondary_google_subject": request.new_google_subject,
            "secondary_email": request.new_email,
        }
    elif request.operation == "RESET_AUTHENTICATOR":
        await session.execute(
            update(AdminTotpFactor)
            .where(AdminTotpFactor.admin_user_id == account.id, AdminTotpFactor.status == "ACTIVE")
            .values(status="RETIRED", retired_at=now)
        )
        await session.execute(
            pg_insert(AdminTotpFactor).values(
                id=uuid7(),
                admin_user_id=account.id,
                secret_encrypted=request.new_totp_encrypted,
                key_version=request.new_totp_key_version,
                status="ACTIVE",
            )
        )
    if changes:
        await session.execute(
            update(AdminUser).where(AdminUser.id == account.id).values(updated_at=now, **changes)
        )
    await session.execute(
        update(AdminRecoveryRequest)
        .where(AdminRecoveryRequest.id == request.id)
        .values(status="COMPLETED", completed_at=now)
    )
    revoked = await revoke_all_sessions(session, account.id, reason="RECOVERY", now=now)
    await android.revoke_devices(session, account.id, reason="RECOVERY", now=now)
    await record_event(
        session,
        admin_user_id=account.id,
        event_type=_EVENTS[request.operation],
        actor=_ACTOR,
        reason=f"Recovery {request.public_id} completed after the 24-hour wait",
    )
    await send_alerts(
        session,
        admin_user_id=account.id,
        alert_type="RECOVERY_COMPLETED",
        recovery_request_id=request.id,
    )
    await record_audit(
        session,
        actor=_ACTOR,
        action="admin.recovery_completed",
        resource_type="admin_recovery",
        resource_id=request.public_id,
        after={"operation": request.operation, "sessions_revoked": revoked},
    )
    username = account.username if request.operation == "RECOVER_USERNAME" else None
    return RecoveryCompleted(request.public_id, request.operation, username, revoked)


async def cancel_recovery(
    session: AsyncSession,
    services: StaffServices,
    context: StaffContext,
    *,
    public_id: str,
    reason: str,
) -> None:
    """A signed-in session of the same account cancels a pending request (step-up checked by
    the caller): the legitimate holder stops a recovery they did not start."""
    reason = clean_reason(reason)
    request = await _request(session, public_id)
    if request.admin_user_id != context.admin_user_id:
        raise AppError(ErrorCode.NOT_FOUND)
    if request.status != "PENDING":
        raise AppError(ErrorCode.CONFLICT_STATE, "This recovery request has already ended.")
    await session.execute(
        update(AdminRecoveryRequest)
        .where(AdminRecoveryRequest.id == request.id)
        .values(
            status="CANCELLED",
            cancelled_at=services.clock(),
            cancelled_by=context.staff_public_id,
            cancel_reason=reason,
        )
    )
    await send_alerts(
        session,
        admin_user_id=context.admin_user_id,
        alert_type="RECOVERY_CANCELLED",
        recovery_request_id=request.id,
    )
    await record_audit(
        session,
        actor=context.actor,
        action="admin.recovery_cancelled",
        resource_type="admin_recovery",
        resource_id=request.public_id,
        reason=reason,
    )


async def recoveries_for(
    session: AsyncSession, context: StaffContext, *, limit: int = 20
) -> list[AdminRecoveryRequest]:
    return list(
        (
            await session.execute(
                select(AdminRecoveryRequest)
                .where(AdminRecoveryRequest.admin_user_id == context.admin_user_id)
                .order_by(AdminRecoveryRequest.requested_at.desc())
                .limit(limit)
            )
        ).scalars()
    )
