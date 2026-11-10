"""Verification flows: the factors of a bootstrap, sign-in, invitation acceptance or recovery,
proven one at a time in a fixed order (owner D-082, D-083 item 1; engineering D-087).

A flow is a short-lived (10 minutes by default, 30 at most), single-use server record reached by
an opaque token. Its required steps, in order:

* ``BOOTSTRAP``: phone OTP → primary Gmail → secondary Gmail → authenticator enrolment; the
  completion then sets the username and password and confirms the first authenticator code.
* ``LOGIN``: password (at the start) → phone OTP → primary Gmail; the completion takes the
  authenticator code (D-082 item 2; the secondary Gmail is not needed for an ordinary sign-in).
* ``INVITATION``: the invited phone → the invited Gmail → authenticator enrolment; the completion
  sets the invitee's own username and password (the Super Admin never sees them, D-012).
* ``RECOVERY``: phone OTP → primary Gmail → secondary Gmail (D-082 items 3 and 6) → the new
  phone, the new Google account or the new authenticator when the operation changes one.
  **Forgot password and forgot username (owner, D-120)** take one of two ways instead: the
  registered phone (OTP) or one trusted Gmail (Google sign-in, primary or secondary), each
  followed by the current authenticator code. The 24-hour wait is the same for every way.

Each phone OTP and Google sign-in is bound to its flow: the Firebase token must have been earned
after the flow began, so an older token is useless here. A wrong factor counts as a failure; the
fifth failure ends the flow. Failures are counted and audited in their own transaction (the
request still fails), and every refusal is the same generic answer.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.firebase import IdentityTokenError
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.staff import AdminAuthFlow, AdminInvitation, AdminUser
from strading.staff.crypto import (
    SECRET_KEY_VERSION,
    new_token,
    new_totp_secret,
    provisioning_uri,
    token_hash,
    totp_secret_text,
)
from strading.staff.records import normalized_phone
from strading.staff.services import StaffServices

Purpose = Literal["BOOTSTRAP", "LOGIN", "INVITATION", "RECOVERY"]
Step = Literal[
    "PASSWORD",
    "PHONE",
    "GOOGLE_PRIMARY",
    "GOOGLE_SECONDARY",
    "NEW_PHONE",
    "NEW_GOOGLE",
    "TOTP_ENROLMENT",
    "GOOGLE_ANY",  # D-120: either trusted Gmail identifies the account
    "AUTHENTICATOR",  # D-120: a code from the account's current authenticator
]
RecoveryMethod = Literal["PHONE", "GMAIL"]
# D-120: the operations with a choice of two ways, and the steps of each.
METHOD_OPERATIONS: Final = frozenset({"RESET_PASSWORD", "RECOVER_USERNAME"})
_METHOD_STEPS: Final[dict[str, tuple[Step, ...]]] = {
    "PHONE": ("PHONE", "AUTHENTICATOR"),
    "GMAIL": ("GOOGLE_ANY", "AUTHENTICATOR"),
}
MAX_FAILURES: Final = 5
# A Firebase token earned up to this long before the flow began still counts (clock skew).
_SKEW: Final = timedelta(seconds=60)
_FLOW_STEPS: Final[dict[str, tuple[Step, ...]]] = {
    "BOOTSTRAP": ("PHONE", "GOOGLE_PRIMARY", "GOOGLE_SECONDARY", "TOTP_ENROLMENT"),
    "LOGIN": ("PASSWORD", "PHONE", "GOOGLE_PRIMARY"),
    "INVITATION": ("PHONE", "GOOGLE_PRIMARY", "TOTP_ENROLMENT"),
    "RECOVERY": ("PHONE", "GOOGLE_PRIMARY", "GOOGLE_SECONDARY"),
}
_RECOVERY_EXTRA: Final[dict[str, tuple[Step, ...]]] = {
    "CHANGE_PHONE": ("NEW_PHONE",),
    "CHANGE_PRIMARY_GMAIL": ("NEW_GOOGLE",),
    "CHANGE_SECONDARY_GMAIL": ("NEW_GOOGLE",),
    "RESET_AUTHENTICATOR": ("TOTP_ENROLMENT",),
}


class FlowRefused(Exception):  # noqa: N818 - a refusal, not a programming error
    """A factor did not match. The failure is recorded before the request fails."""


@dataclass(frozen=True, slots=True)
class FlowState:
    next_step: Step | None
    completed_steps: tuple[str, ...]
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Enrolment:
    otpauth_uri: str
    secret: str


def _steps(purpose: str, operation: str | None, method: str | None) -> tuple[Step, ...]:
    if purpose == "RECOVERY" and method is not None:
        return _METHOD_STEPS[method]
    steps = _FLOW_STEPS[purpose]
    if purpose == "RECOVERY" and operation is not None:
        steps = steps + _RECOVERY_EXTRA.get(operation, ())
    return steps


def required_steps(flow: AdminAuthFlow) -> tuple[Step, ...]:
    return _steps(flow.purpose, flow.recovery_operation, flow.recovery_method)


def next_step(flow: AdminAuthFlow) -> Step | None:
    done = set(flow.completed_steps)
    return next((step for step in required_steps(flow) if step not in done), None)


def state_of(flow: AdminAuthFlow) -> FlowState:
    return FlowState(next_step(flow), tuple(flow.completed_steps), flow.expires_at)


async def create_flow(
    session: AsyncSession,
    services: StaffServices,
    *,
    purpose: Purpose,
    admin_user_id: uuid.UUID | None = None,
    invitation_id: uuid.UUID | None = None,
    bootstrap_token_id: uuid.UUID | None = None,
    recovery_operation: str | None = None,
    recovery_method: str | None = None,
    completed: tuple[Step, ...] = (),
) -> tuple[str, FlowState]:
    token = new_token()
    now = services.clock()
    expires = now + services.flow_ttl
    await session.execute(
        pg_insert(AdminAuthFlow).values(
            id=uuid7(),
            token_hash=token_hash(token),
            purpose=purpose,
            admin_user_id=admin_user_id,
            invitation_id=invitation_id,
            bootstrap_token_id=bootstrap_token_id,
            recovery_operation=recovery_operation,
            recovery_method=recovery_method,
            completed_steps=list(completed),
            created_at=now,
            expires_at=expires,
        )
    )
    first = _steps(purpose, recovery_operation, recovery_method)
    pending = next((step for step in first if step not in completed), None)
    return token, FlowState(pending, completed, expires)


async def load_flow(
    session: AsyncSession, services: StaffServices, token: str, *, purpose: Purpose | None = None
) -> AdminAuthFlow:
    """The live flow for ``token``, locked; ``ADMIN_FLOW_INVALID`` otherwise."""
    if not token or len(token) > 128:
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    flow = (
        await session.execute(
            select(AdminAuthFlow)
            .where(AdminAuthFlow.token_hash == token_hash(token))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if (
        flow is None
        or flow.consumed_at is not None
        or flow.expires_at <= services.clock()
        or flow.failed_attempts >= MAX_FAILURES
        or (purpose is not None and flow.purpose != purpose)
    ):
        raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
    return flow


async def record_failure(
    session: AsyncSession, services: StaffServices, token: str, *, step: str
) -> None:
    """Count one failed factor on the flow (its own transaction); the fifth ends it."""
    flow = (
        await session.execute(
            select(AdminAuthFlow)
            .where(AdminAuthFlow.token_hash == token_hash(token))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if flow is None or flow.consumed_at is not None:
        return
    failures = flow.failed_attempts + 1
    values: dict[str, object] = {"failed_attempts": failures}
    if failures >= MAX_FAILURES:
        values["consumed_at"] = services.clock()
    await session.execute(update(AdminAuthFlow).where(AdminAuthFlow.id == flow.id).values(**values))
    await record_audit(
        session,
        actor=Actor.system("admin-auth"),
        action="admin.verification_failed",
        resource_type="admin_auth_flow",
        resource_id=flow.purpose,
        after={"step": step, "failures": failures},
    )


def _expect(flow: AdminAuthFlow, *allowed: Step) -> Step:
    step = next_step(flow)
    if step is None or step not in allowed:
        raise AppError(ErrorCode.CONFLICT_STATE, "This verification step is not expected now.")
    return step


async def _complete_step(
    session: AsyncSession, flow: AdminAuthFlow, step: Step, **values: object
) -> None:
    steps = [*flow.completed_steps, step]
    await session.execute(
        update(AdminAuthFlow)
        .where(AdminAuthFlow.id == flow.id)
        .values(completed_steps=steps, **values)
    )
    flow.completed_steps = steps
    for name, value in values.items():
        setattr(flow, name, value)


def _fresh(auth_time: datetime, flow: AdminAuthFlow) -> bool:
    return auth_time >= flow.created_at - _SKEW


async def _account(session: AsyncSession, flow: AdminAuthFlow) -> AdminUser:
    if flow.admin_user_id is None:
        raise FlowRefused
    return (
        await session.execute(select(AdminUser).where(AdminUser.id == flow.admin_user_id))
    ).scalar_one()


async def _invitation(session: AsyncSession, flow: AdminAuthFlow) -> AdminInvitation:
    return (
        await session.execute(
            select(AdminInvitation).where(AdminInvitation.id == flow.invitation_id)
        )
    ).scalar_one()


async def _phone_in_use(session: AsyncSession, lookup: bytes) -> bool:
    found = (
        await session.execute(select(AdminUser.id).where(AdminUser.phone_lookup_hash == lookup))
    ).scalar_one_or_none()
    return found is not None


async def _google_in_use(session: AsyncSession, subject: str) -> bool:
    found = (
        await session.execute(
            select(AdminUser.id).where(
                (AdminUser.primary_google_subject == subject)
                | (AdminUser.secondary_google_subject == subject)
            )
        )
    ).scalar_one_or_none()
    return found is not None


async def verify_phone_step(
    session: AsyncSession, services: StaffServices, flow: AdminAuthFlow, id_token: str
) -> FlowState:
    """Phone OTP (Firebase Phone Auth): the account's phone, the invited phone, the phone being
    enrolled at bootstrap, or a recovery's new phone."""
    step = _expect(flow, "PHONE", "NEW_PHONE")
    try:
        identity = await services.identity.verify(id_token)
    except IdentityTokenError:
        raise FlowRefused from None
    if not _fresh(identity.auth_time, flow):
        raise FlowRefused
    e164 = normalized_phone(identity.phone_number, services.settings)
    lookup = services.vault.lookup_hash(e164)
    store = False
    if flow.purpose == "BOOTSTRAP" or step == "NEW_PHONE":
        if await _phone_in_use(session, lookup):
            raise FlowRefused
        store = True
    elif flow.purpose == "INVITATION":
        invitation = await _invitation(session, flow)
        if invitation.phone_lookup_hash != lookup or await _phone_in_use(session, lookup):
            raise FlowRefused
        store = True
    elif flow.purpose == "RECOVERY":
        # The account is identified by its phone (recovery works without the username, D-082
        # item 3); only the Super Admin profile has the two Gmail accounts recovery needs.
        account = (
            await session.execute(
                select(AdminUser).where(
                    AdminUser.phone_lookup_hash == lookup, AdminUser.role == "SUPER_ADMIN"
                )
            )
        ).scalar_one_or_none()
        if account is None:
            raise FlowRefused
        await _complete_step(session, flow, step, admin_user_id=account.id)
        return state_of(flow)
    else:
        account = await _account(session, flow)
        if account.phone_lookup_hash != lookup:
            raise FlowRefused
    values: dict[str, object] = {}
    if store:
        protected = services.vault.protect(e164)
        values = {
            "phone_encrypted": protected.encrypted,
            "phone_key_version": protected.key_version,
            "phone_lookup_hash": protected.lookup_hash,
            "phone_hmac_key_version": protected.hmac_key_version,
            "phone_last4": protected.last4,
        }
    await _complete_step(session, flow, step, **values)
    return state_of(flow)


async def verify_google_step(  # noqa: PLR0912 - one branch per flow and step
    session: AsyncSession,
    services: StaffServices,
    flow: AdminAuthFlow,
    id_token: str,
    *,
    iap_subject: str | None = None,
) -> FlowState:
    """Google OAuth/OIDC (D-082 item 4): the primary or secondary trusted Gmail, the invited
    Gmail, or a recovery's new Gmail. Only verified account identifiers are kept.

    Behind IAP (``iap_subject``, D-127) a trusted-Gmail step must use the same Google account
    that IAP admitted; only a recovery's or invitation's *new* Gmail may differ."""
    step = _expect(flow, "GOOGLE_PRIMARY", "GOOGLE_SECONDARY", "NEW_GOOGLE", "GOOGLE_ANY")
    try:
        identity = await services.identity.verify_google(id_token)
    except IdentityTokenError:
        raise FlowRefused from None
    if iap_subject is not None and step != "NEW_GOOGLE" and identity.subject != iap_subject:
        raise FlowRefused
    if not _fresh(identity.auth_time, flow):
        raise FlowRefused
    values: dict[str, object] = {}
    if step == "GOOGLE_ANY":
        # D-120: either trusted Gmail identifies the Super Admin profile, like the phone does.
        account = (
            await session.execute(
                select(AdminUser).where(
                    (AdminUser.primary_google_subject == identity.subject)
                    | (AdminUser.secondary_google_subject == identity.subject),
                    AdminUser.role == "SUPER_ADMIN",
                )
            )
        ).scalar_one_or_none()
        if account is None:
            raise FlowRefused
        await _complete_step(session, flow, step, admin_user_id=account.id)
        return state_of(flow)
    if flow.purpose in {"BOOTSTRAP", "INVITATION"}:
        if await _google_in_use(session, identity.subject):
            raise FlowRefused
        if flow.purpose == "INVITATION":
            invitation = await _invitation(session, flow)
            if invitation.email.lower() != identity.email:
                raise FlowRefused
        if step == "GOOGLE_PRIMARY":
            values = {"primary_google_subject": identity.subject, "primary_email": identity.email}
        else:
            if identity.subject == flow.primary_google_subject:
                raise FlowRefused  # D-082 item 6: two different accounts, never one
            values = {
                "secondary_google_subject": identity.subject,
                "secondary_email": identity.email,
            }
    elif step == "NEW_GOOGLE":
        if await _google_in_use(session, identity.subject):
            raise FlowRefused
        values = {"new_google_subject": identity.subject, "new_email": identity.email}
    else:
        account = await _account(session, flow)
        expected = (
            account.primary_google_subject
            if step == "GOOGLE_PRIMARY"
            else account.secondary_google_subject
        )
        if expected is None or expected != identity.subject:
            raise FlowRefused
    await _complete_step(session, flow, step, **values)
    return state_of(flow)


async def verify_authenticator_step(
    session: AsyncSession, services: StaffServices, flow: AdminAuthFlow, code: str
) -> FlowState:
    """D-120: a fresh code from the identified account's current authenticator."""
    from strading.staff.auth import check_account_totp  # noqa: PLC0415 - auth imports this module

    _expect(flow, "AUTHENTICATOR")
    account = await _account(session, flow)
    if not await check_account_totp(session, services, account.id, code):
        raise FlowRefused
    await _complete_step(session, flow, "AUTHENTICATOR")
    return state_of(flow)


async def enrol_totp_step(
    session: AsyncSession, services: StaffServices, flow: AdminAuthFlow
) -> Enrolment:
    """A new authenticator secret, shown once (the code is confirmed at completion)."""
    _expect(flow, "TOTP_ENROLMENT")
    secret = new_totp_secret()
    if flow.purpose == "RECOVERY":
        label = (await _account(session, flow)).username
    else:
        label = flow.primary_email or "staff"
    await _complete_step(
        session,
        flow,
        "TOTP_ENROLMENT",
        totp_secret_encrypted=services.secrets.seal(secret),
        totp_key_version=SECRET_KEY_VERSION,
    )
    return Enrolment(provisioning_uri(secret, account=label), totp_secret_text(secret))


def require_complete(flow: AdminAuthFlow) -> None:
    if next_step(flow) is not None:
        raise AppError(ErrorCode.CONFLICT_STATE, "Complete every verification step first.")


async def consume(session: AsyncSession, flow: AdminAuthFlow, *, now: datetime) -> None:
    await session.execute(
        update(AdminAuthFlow).where(AdminAuthFlow.id == flow.id).values(consumed_at=now)
    )
