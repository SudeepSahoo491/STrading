"""Staff authentication: Super Admin bootstrap, sign-in, the session, step-up, logout, password
change, session revocation, recovery and invitation acceptance (owner D-082, D-083; D-087).

The verification steps are shared by every flow: ``/auth/flow/phone`` (Firebase phone OTP),
``/auth/flow/google`` (Google sign-in) and ``/auth/flow/authenticator`` (enrolment). A wrong
factor answers ``401 ADMIN_SIGN_IN_FAILED``, counted on the flow; a flow that is unknown,
expired, spent or failed five times answers ``401 ADMIN_FLOW_INVALID``.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.admin_api.deps import (
    SESSION_COOKIE,
    Db,
    public_flow,
    signed_in,
    staff_services,
)
from strading.core.envelope import ErrorEnvelope, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.engine import Database
from strading.db.models.staff import AdminAuthFlow, AdminSecurityAlert
from strading.staff import auth as staff_auth
from strading.staff import flows, invitations, recovery
from strading.staff.flows import FlowRefused, FlowState
from strading.staff.permissions import capabilities_of
from strading.staff.services import StaffServices
from strading.staff.sessions import IssuedSession, StaffContext

router = APIRouter(prefix="/v1/admin", tags=["admin-auth"])

PublicFlow = Annotated[StaffServices, Depends(public_flow)]
Me = Annotated[StaffContext, Depends(signed_in())]
MeStepUp = Annotated[StaffContext, Depends(signed_in(step_up=True))]
Token = Annotated[str, Field(min_length=16, max_length=128)]
IdToken = Annotated[str, Field(min_length=16, max_length=4096)]
Code = Annotated[str, Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")]
Password = Annotated[str, Field(min_length=1, max_length=128)]
RecoveryId = Annotated[str, Path(min_length=8, max_length=20)]
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Not signed in, or a factor or flow is invalid."},
    403: {"model": ErrorEnvelope, "description": "CSRF or step-up required."},
    409: {"model": ErrorEnvelope, "description": "Not expected in the current state."},
    429: {"model": ErrorEnvelope, "description": "Rate limited."},
}


# ---- models -----------------------------------------------------------------------------------
class FirebaseWebConfig(StrictModel):
    project_id: str | None
    api_key: str | None
    auth_domain: str | None
    emulator_url: str | None


class AuthConfigOut(StrictModel):
    firebase: FirebaseWebConfig
    idle_timeout_seconds: int
    absolute_lifetime_seconds: int
    step_up_seconds: int


class FlowOut(StrictModel):
    flow_token: str
    next_step: str | None
    completed_steps: list[str]
    expires_at: datetime


class StepOut(StrictModel):
    next_step: str | None
    completed_steps: list[str]
    expires_at: datetime


class BootstrapIn(StrictModel):
    bootstrap_token: Token


class LoginIn(StrictModel):
    username: Annotated[str, Field(min_length=1, max_length=64)]
    password: Password


class FlowIn(StrictModel):
    flow_token: Token


class PhoneStepIn(FlowIn):
    firebase_id_token: IdToken


class GoogleStepIn(FlowIn):
    google_id_token: IdToken


class EnrolmentOut(StrictModel):
    otpauth_uri: str
    secret: str


class AccountSetupIn(FlowIn):
    username: Annotated[str, Field(min_length=4, max_length=32)]
    password: Password
    totp_code: Code


class AccountOut(StrictModel):
    staff_id: str
    username: str
    role: str
    status: str


class LoginCompleteIn(FlowIn):
    totp_code: Code


class StaffOut(StrictModel):
    staff_id: str
    username: str
    role: str


class RecoveryOut(StrictModel):
    recovery_id: str
    operation: str
    status: str
    requested_at: datetime
    effective_at: datetime


class SessionOut(StrictModel):
    staff: StaffOut
    capabilities: list[str]
    session_id: str
    csrf_token: str
    absolute_expires_at: datetime
    idle_timeout_seconds: int
    step_up_valid_until: datetime | None
    pending_recoveries: list[RecoveryOut]


class StepUpIn(StrictModel):
    password: Password
    totp_code: Code


class StepUpOut(StrictModel):
    step_up_valid_until: datetime


class PasswordIn(StrictModel):
    new_password: Password


class RevokedOut(StrictModel):
    sessions_revoked: int


class LoggedOut(StrictModel):
    logged_out: bool


class SessionItem(StrictModel):
    session_id: str
    client_type: str
    created_at: datetime
    last_seen_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None
    revoke_reason: str | None
    current: bool


class SessionList(StrictModel):
    items: list[SessionItem]


class AlertItem(StrictModel):
    alert_type: str
    channel: str
    created_at: datetime


class AlertList(StrictModel):
    items: list[AlertItem]


class RecoveryStartIn(StrictModel):
    operation: recovery.Operation


class RecoveryRequestIn(FlowIn):
    new_password: Password | None = None
    totp_code: Code | None = None


class RecoveryRequestedOut(StrictModel):
    recovery_id: str
    operation: str
    effective_at: datetime
    complete_before: datetime
    completion_token: str


class RecoveryCompleteIn(StrictModel):
    completion_token: Token


class RecoveryCompletedOut(StrictModel):
    recovery_id: str
    operation: str
    username: str | None
    sessions_revoked: int


class ReasonIn(StrictModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class RecoveryList(StrictModel):
    items: list[RecoveryOut]


class InvitationAcceptIn(StrictModel):
    invitation_token: Token


# ---- helpers ----------------------------------------------------------------------------------
def _flow_out(token: str, state: FlowState) -> FlowOut:
    return FlowOut(
        flow_token=token,
        next_step=state.next_step,
        completed_steps=list(state.completed_steps),
        expires_at=state.expires_at,
    )


def _step_out(state: FlowState) -> StepOut:
    return StepOut(
        next_step=state.next_step,
        completed_steps=list(state.completed_steps),
        expires_at=state.expires_at,
    )


async def _flow_step[T](
    db: Database,
    services: StaffServices,
    token: str,
    step: str,
    action: Callable[[AsyncSession, AdminAuthFlow], Awaitable[T]],
) -> T:
    """Run one step on the locked flow; a wrong factor is counted, then refused."""
    try:
        async with db.transaction() as session:
            flow = await flows.load_flow(session, services, token)
            return await action(session, flow)
    except FlowRefused:
        async with db.transaction() as session:
            await flows.record_failure(session, services, token, step=step)
            if step == "LOGIN_AUTHENTICATOR":
                await staff_auth.record_sign_in_failure(
                    session, staff_public_id=None, stage="AUTHENTICATOR"
                )
        raise AppError(ErrorCode.ADMIN_SIGN_IN_FAILED) from None


def _set_cookie(response: Response, issued: IssuedSession, services: StaffServices) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        issued.token,
        max_age=int(services.absolute_lifetime.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def _clear_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")


def _recovery_out(item: object) -> RecoveryOut:
    return RecoveryOut(
        recovery_id=item.public_id,  # type: ignore[attr-defined]
        operation=item.operation,  # type: ignore[attr-defined]
        status=item.status,  # type: ignore[attr-defined]
        requested_at=item.requested_at,  # type: ignore[attr-defined]
        effective_at=item.effective_at,  # type: ignore[attr-defined]
    )


async def _session_out(
    db: Database, services: StaffServices, context: StaffContext, *, session_token: str
) -> SessionOut:
    async with db.transaction() as session:
        capabilities = await capabilities_of(
            session, role=context.role, admin_user_id=context.admin_user_id
        )
        pending = [
            item
            for item in await recovery.recoveries_for(session, context)
            if item.status == "PENDING"
        ]
    step_up_until = (
        None if context.step_up_at is None else context.step_up_at + services.step_up_max_age
    )
    return SessionOut(
        staff=StaffOut(
            staff_id=context.staff_public_id, username=context.username, role=context.role
        ),
        capabilities=sorted(capabilities),
        session_id=context.session_public_id,
        csrf_token=services.secrets.csrf_token(session_token),
        absolute_expires_at=context.absolute_expires_at,
        idle_timeout_seconds=int(services.idle_timeout.total_seconds()),
        step_up_valid_until=step_up_until,
        pending_recoveries=[_recovery_out(item) for item in pending],
    )


# ---- public configuration ------------------------------------------------------------------------
@router.get("/auth/config", response_model=SuccessEnvelope[AuthConfigOut], responses=_ERRORS)
async def auth_config(services: PublicFlow) -> SuccessEnvelope[AuthConfigOut]:
    """The public Firebase web configuration and the session limits (no secrets)."""
    settings = services.settings
    return success(
        AuthConfigOut(
            firebase=FirebaseWebConfig(
                project_id=settings.firebase_project_id,
                api_key=settings.admin_firebase_web_api_key,
                auth_domain=settings.admin_firebase_auth_domain,
                emulator_url=settings.admin_firebase_emulator_url,
            ),
            idle_timeout_seconds=int(services.idle_timeout.total_seconds()),
            absolute_lifetime_seconds=int(services.absolute_lifetime.total_seconds()),
            step_up_seconds=int(services.step_up_max_age.total_seconds()),
        )
    )


# ---- bootstrap ---------------------------------------------------------------------------------
@router.post(
    "/bootstrap", status_code=201, response_model=SuccessEnvelope[FlowOut], responses=_ERRORS
)
async def start_bootstrap(
    body: BootstrapIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[FlowOut]:
    """The one-time first-run setup (D-082 item 7). ``404`` once the Super Admin exists."""
    async with db.transaction() as session:
        token, state = await staff_auth.start_bootstrap(session, services, body.bootstrap_token)
    return success(_flow_out(token, state))


@router.post(
    "/bootstrap/complete",
    status_code=201,
    response_model=SuccessEnvelope[AccountOut],
    responses=_ERRORS,
)
async def complete_bootstrap(
    body: AccountSetupIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[AccountOut]:
    async def action(session: AsyncSession, flow: AdminAuthFlow) -> staff_auth.NewAccount:
        if flow.purpose != "BOOTSTRAP":
            raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
        return await staff_auth.complete_bootstrap(
            session,
            services,
            flow,
            username=body.username,
            password=body.password,
            totp_code=body.totp_code,
        )

    account = await _flow_step(db, services, body.flow_token, "BOOTSTRAP_COMPLETE", action)
    return success(
        AccountOut(
            staff_id=account.staff_public_id,
            username=account.username,
            role="SUPER_ADMIN",
            status="ACTIVE",
        )
    )


# ---- sign-in -----------------------------------------------------------------------------------
@router.post(
    "/auth/login", status_code=201, response_model=SuccessEnvelope[FlowOut], responses=_ERRORS
)
async def start_login(body: LoginIn, services: PublicFlow, db: Db) -> SuccessEnvelope[FlowOut]:
    """Step 1 of D-082 item 2: username and password. Then phone OTP, primary Gmail and the
    authenticator code."""
    await services.rate_limiter.hit(
        "admin.login.account",
        body.username.casefold(),
        limit=services.settings.admin_login_limit_per_account_per_hour,
        window_seconds=3600,
    )
    try:
        async with db.transaction() as session:
            token, state = await staff_auth.start_login(
                session, services, username=body.username, password=body.password
            )
    except staff_auth.SignInRefused as refused:
        async with db.transaction() as session:
            await staff_auth.record_sign_in_failure(
                session, staff_public_id=refused.staff_public_id, stage="PASSWORD"
            )
        raise AppError(ErrorCode.ADMIN_SIGN_IN_FAILED) from None
    return success(_flow_out(token, state))


@router.post("/auth/flow/phone", response_model=SuccessEnvelope[StepOut], responses=_ERRORS)
async def phone_step(body: PhoneStepIn, services: PublicFlow, db: Db) -> SuccessEnvelope[StepOut]:
    async def action(session: AsyncSession, flow: AdminAuthFlow) -> FlowState:
        return await flows.verify_phone_step(session, services, flow, body.firebase_id_token)

    return success(_step_out(await _flow_step(db, services, body.flow_token, "PHONE", action)))


@router.post("/auth/flow/google", response_model=SuccessEnvelope[StepOut], responses=_ERRORS)
async def google_step(body: GoogleStepIn, services: PublicFlow, db: Db) -> SuccessEnvelope[StepOut]:
    async def action(session: AsyncSession, flow: AdminAuthFlow) -> FlowState:
        return await flows.verify_google_step(session, services, flow, body.google_id_token)

    return success(_step_out(await _flow_step(db, services, body.flow_token, "GOOGLE", action)))


@router.post(
    "/auth/flow/authenticator", response_model=SuccessEnvelope[EnrolmentOut], responses=_ERRORS
)
async def authenticator_enrolment(
    body: FlowIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[EnrolmentOut]:
    """A new authenticator secret for bootstrap, invitation acceptance or an authenticator
    reset (shown once; confirmed by the first code at completion)."""
    async with db.transaction() as session:
        flow = await flows.load_flow(session, services, body.flow_token)
        enrolment = await flows.enrol_totp_step(session, services, flow)
    return success(EnrolmentOut(otpauth_uri=enrolment.otpauth_uri, secret=enrolment.secret))


@router.post("/auth/login/complete", response_model=SuccessEnvelope[SessionOut], responses=_ERRORS)
async def complete_login(
    body: LoginCompleteIn, request: Request, response: Response, services: PublicFlow, db: Db
) -> SuccessEnvelope[SessionOut]:
    async def action(
        session: AsyncSession, flow: AdminAuthFlow
    ) -> tuple[IssuedSession, StaffContext]:
        if flow.purpose != "LOGIN":
            raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
        issued, user = await staff_auth.complete_login(
            session,
            services,
            flow,
            totp_code=body.totp_code,
            user_agent=request.headers.get("user-agent"),
        )
        now = services.clock()
        context = StaffContext(
            admin_user_id=user.id,
            staff_public_id=user.public_id,
            username=user.username,
            role=user.role,
            session_id=uuid.uuid4(),
            session_public_id=issued.session_public_id,
            csrf_hash=b"",
            created_at=now,
            last_seen_at=now,
            absolute_expires_at=issued.absolute_expires_at,
            step_up_at=None,
        )
        return issued, context

    issued, context = await _flow_step(db, services, body.flow_token, "LOGIN_AUTHENTICATOR", action)
    _set_cookie(response, issued, services)
    return success(await _session_out(db, services, context, session_token=issued.token))


# ---- the signed-in session ----------------------------------------------------------------------
@router.get("/auth/session", response_model=SuccessEnvelope[SessionOut], responses=_ERRORS)
async def current_session(request: Request, me: Me, db: Db) -> SuccessEnvelope[SessionOut]:
    services = staff_services(request)
    token = request.cookies.get(SESSION_COOKIE, "")
    return success(await _session_out(db, services, me, session_token=token))


@router.post("/auth/step-up", response_model=SuccessEnvelope[StepUpOut], responses=_ERRORS)
async def step_up(body: StepUpIn, request: Request, me: Me, db: Db) -> SuccessEnvelope[StepUpOut]:
    """Fresh password and authenticator code for the sensitive actions (5 minutes)."""
    services = staff_services(request)
    await services.rate_limiter.hit(
        "admin.step_up",
        me.staff_public_id,
        limit=services.settings.admin_step_up_limit_per_hour,
        window_seconds=3600,
    )
    try:
        async with db.transaction() as session:
            at = await staff_auth.step_up(
                session, services, me, password=body.password, totp_code=body.totp_code
            )
    except staff_auth.StepUpRefused:
        async with db.transaction() as session:
            await staff_auth.record_step_up_failure(session, me)
        raise AppError(ErrorCode.ADMIN_SIGN_IN_FAILED) from None
    return success(StepUpOut(step_up_valid_until=at + services.step_up_max_age))


@router.post("/auth/logout", response_model=SuccessEnvelope[LoggedOut], responses=_ERRORS)
async def logout(
    request: Request, response: Response, me: Me, db: Db
) -> SuccessEnvelope[LoggedOut]:
    async with db.transaction() as session:
        await staff_auth.logout(session, staff_services(request), me)
    _clear_cookie(response)
    return success(LoggedOut(logged_out=True))


@router.post("/auth/password", response_model=SuccessEnvelope[RevokedOut], responses=_ERRORS)
async def change_password(
    body: PasswordIn, request: Request, me: MeStepUp, db: Db
) -> SuccessEnvelope[RevokedOut]:
    """D-082 item 5: after step-up; every other session of the account ends."""
    async with db.transaction() as session:
        revoked = await staff_auth.change_password(
            session, staff_services(request), me, new_password=body.new_password
        )
    return success(RevokedOut(sessions_revoked=revoked))


@router.get("/auth/sessions", response_model=SuccessEnvelope[SessionList], responses=_ERRORS)
async def list_sessions(me: Me, db: Db) -> SuccessEnvelope[SessionList]:
    async with db.transaction() as session:
        rows = await staff_auth.my_sessions(session, me)
    return success(
        SessionList(
            items=[
                SessionItem(
                    session_id=row.public_id,
                    client_type=row.client_type,
                    created_at=row.created_at,
                    last_seen_at=row.last_seen_at,
                    absolute_expires_at=row.absolute_expires_at,
                    revoked_at=row.revoked_at,
                    revoke_reason=row.revoke_reason,
                    current=row.id == me.session_id,
                )
                for row in rows
            ]
        )
    )


@router.post(
    "/auth/sessions/revoke-all", response_model=SuccessEnvelope[RevokedOut], responses=_ERRORS
)
async def revoke_all(
    request: Request, response: Response, me: MeStepUp, db: Db
) -> SuccessEnvelope[RevokedOut]:
    """End every session of the account, this one included (step-up)."""
    async with db.transaction() as session:
        revoked = await staff_auth.revoke_every_session(session, staff_services(request), me)
    _clear_cookie(response)
    return success(RevokedOut(sessions_revoked=revoked))


@router.get("/auth/alerts", response_model=SuccessEnvelope[AlertList], responses=_ERRORS)
async def my_alerts(me: Me, db: Db) -> SuccessEnvelope[AlertList]:
    """The account's security alerts (every channel), newest first."""
    async with db.transaction() as session:
        rows = (
            await session.execute(
                select(AdminSecurityAlert)
                .where(AdminSecurityAlert.admin_user_id == me.admin_user_id)
                .order_by(AdminSecurityAlert.created_at.desc())
                .limit(100)
            )
        ).scalars()
        items = [
            AlertItem(alert_type=row.alert_type, channel=row.channel, created_at=row.created_at)
            for row in rows
        ]
    return success(AlertList(items=items))


# ---- recovery (D-082 item 3) ---------------------------------------------------------------------
@router.post(
    "/recovery", status_code=201, response_model=SuccessEnvelope[FlowOut], responses=_ERRORS
)
async def start_recovery(
    body: RecoveryStartIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[FlowOut]:
    async with db.transaction() as session:
        token, state = await recovery.start_recovery(session, services, body.operation)
    return success(_flow_out(token, state))


@router.post(
    "/recovery/request",
    status_code=201,
    response_model=SuccessEnvelope[RecoveryRequestedOut],
    responses=_ERRORS,
)
async def request_recovery(
    body: RecoveryRequestIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[RecoveryRequestedOut]:
    """Records the change; it takes effect no earlier than 24 hours later, with alerts."""

    async def action(session: AsyncSession, flow: AdminAuthFlow) -> recovery.RecoveryRequested:
        if flow.purpose != "RECOVERY":
            raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
        return await recovery.request_recovery(
            session, services, flow, new_password=body.new_password, totp_code=body.totp_code
        )

    requested = await _flow_step(db, services, body.flow_token, "RECOVERY_REQUEST", action)
    return success(
        RecoveryRequestedOut(
            recovery_id=requested.public_id,
            operation=requested.operation,
            effective_at=requested.effective_at,
            complete_before=requested.complete_before,
            completion_token=requested.completion_token,
        )
    )


@router.post(
    "/recovery/{recovery_id}/complete",
    response_model=SuccessEnvelope[RecoveryCompletedOut],
    responses=_ERRORS,
)
async def complete_recovery(
    recovery_id: RecoveryId, body: RecoveryCompleteIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[RecoveryCompletedOut]:
    async with db.transaction() as session:
        done = await recovery.complete_recovery(
            session, services, public_id=recovery_id, completion_token=body.completion_token
        )
    return success(
        RecoveryCompletedOut(
            recovery_id=done.public_id,
            operation=done.operation,
            username=done.username,
            sessions_revoked=done.sessions_revoked,
        )
    )


@router.post(
    "/recovery/{recovery_id}/cancel", response_model=SuccessEnvelope[RecoveryOut], responses=_ERRORS
)
async def cancel_recovery(
    recovery_id: RecoveryId, body: ReasonIn, request: Request, me: MeStepUp, db: Db
) -> SuccessEnvelope[RecoveryOut]:
    async with db.transaction() as session:
        await recovery.cancel_recovery(
            session, staff_services(request), me, public_id=recovery_id, reason=body.reason
        )
        items = await recovery.recoveries_for(session, me)
    item = next(row for row in items if row.public_id == recovery_id.upper())
    return success(_recovery_out(item))


@router.get("/recovery", response_model=SuccessEnvelope[RecoveryList], responses=_ERRORS)
async def my_recoveries(me: Me, db: Db) -> SuccessEnvelope[RecoveryList]:
    async with db.transaction() as session:
        items = await recovery.recoveries_for(session, me)
    return success(RecoveryList(items=[_recovery_out(item) for item in items]))


# ---- invitation acceptance (D-012) ---------------------------------------------------------------
@router.post(
    "/invitations/accept",
    status_code=201,
    response_model=SuccessEnvelope[FlowOut],
    responses=_ERRORS,
)
async def start_acceptance(
    body: InvitationAcceptIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[FlowOut]:
    async with db.transaction() as session:
        token, state = await invitations.start_acceptance(session, services, body.invitation_token)
    return success(_flow_out(token, state))


@router.post(
    "/invitations/accept/complete",
    status_code=201,
    response_model=SuccessEnvelope[AccountOut],
    responses=_ERRORS,
)
async def complete_acceptance(
    body: AccountSetupIn, services: PublicFlow, db: Db
) -> SuccessEnvelope[AccountOut]:
    """The invitee's own username and password; the account then awaits Super Admin approval
    with zero permissions (D-083 item 1)."""

    async def action(session: AsyncSession, flow: AdminAuthFlow) -> staff_auth.NewAccount:
        if flow.purpose != "INVITATION":
            raise AppError(ErrorCode.ADMIN_FLOW_INVALID)
        return await invitations.complete_acceptance(
            session,
            services,
            flow,
            username=body.username,
            password=body.password,
            totp_code=body.totp_code,
        )

    account = await _flow_step(db, services, body.flow_token, "INVITATION_COMPLETE", action)
    return success(
        AccountOut(
            staff_id=account.staff_public_id,
            username=account.username,
            role="ADMIN",
            status="PENDING_APPROVAL",
        )
    )
