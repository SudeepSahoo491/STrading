"""Admin API dependencies: staff authentication, CSRF, the central capability check, step-up and
rate limits (SECURITY_MODEL §3.2, §4, §10; owner D-080 item 1, D-083; engineering D-087).

Every admin route uses exactly one of three gates:

* ``require(capability, step_up=...)``: a signed-in staff member holding ``capability``
  (``staff.permissions``), with a fresh step-up when the action is sensitive (🔐 in the security
  matrix). This is the only place that turns a session into a ``StaffPrincipal``.
* ``signed_in(...)``: the staff member's own session (who am I, step-up, logout, password).
* ``public_flow``: the pre-session verification flows (bootstrap, sign-in, invitation,
  recovery), limited per IP.

Consumer credentials never work here: the admin API reads only its own session cookie and
refuses any request carrying an ``Authorization`` header (consumer bearer tokens included).
On every state-changing request the session's CSRF token must come back in ``X-CSRF-Token``;
the origin check (``admin_api.security``) refuses cross-site requests first.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Final

from fastapi import Depends, Request
from sqlalchemy import select

from strading.audit.writer import record_audit
from strading.auth.security_log import security_event
from strading.auth.staff import StaffPrincipal
from strading.core.client_ip import client_ip as resolve_client_ip
from strading.core.errors import AppError, ErrorCode
from strading.core.request_context import bind_audit_client
from strading.db.engine import Database
from strading.db.models.staff import AdminUser
from strading.staff import sessions
from strading.staff.iap import iap_identity
from strading.staff.permissions import Capability, has_capability
from strading.staff.services import StaffServices
from strading.staff.sessions import StaffContext

logger = logging.getLogger(__name__)

SESSION_COOKIE: Final = "__Host-strading-admin"
# The Android Super Admin app's access token (P11A, D-106). Not ``Authorization``: that header
# stays refused, so a consumer bearer token can never reach this API.
ANDROID_TOKEN_HEADER: Final = "X-Staff-Session"  # noqa: S105 - a header name
CSRF_HEADER: Final = "X-CSRF-Token"
UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_CONTEXT_STATE: Final = "staff_context"
# Markers read by the route-coverage tests.
CAPABILITY_MARK: Final = "__strading_capability__"
STEP_UP_MARK: Final = "__strading_step_up__"
SIGNED_IN_MARK: Final = "__strading_signed_in__"
PUBLIC_MARK: Final = "__strading_public_flow__"


def staff_services(request: Request) -> StaffServices:
    services: StaffServices | None = getattr(request.app.state, "staff_services", None)
    if services is None or getattr(request.app.state, "db", None) is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return services


def database(request: Request) -> Database:
    db: Database | None = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return db


Services = Annotated[StaffServices, Depends(staff_services)]
Db = Annotated[Database, Depends(database)]


async def staff_context(request: Request) -> StaffContext:
    cached: StaffContext | None = getattr(request.state, _CONTEXT_STATE, None)
    if cached is not None:
        return cached
    services = staff_services(request)
    if "authorization" in request.headers:
        # The admin API never accepts bearer tokens: a consumer token is refused outright.
        raise AppError(ErrorCode.UNAUTHENTICATED)
    token = request.cookies.get(SESSION_COOKIE)
    android_token = request.headers.get(ANDROID_TOKEN_HEADER)
    if token and android_token:
        raise AppError(ErrorCode.UNAUTHENTICATED)  # one credential only, never a mix
    if android_token:
        context = await sessions.authenticate_android(database(request), services, android_token)
        bind_audit_client(
            {
                "type": "ANDROID",
                "session": context.session_public_id,
                "device": context.device_public_id or "",
            }
        )
    elif token:
        context = await sessions.authenticate(database(request), services, token)
    else:
        raise AppError(ErrorCode.UNAUTHENTICATED)
    iap = iap_identity(request.scope)
    if iap is not None:
        await _require_own_google_account(database(request), context, iap.subject)
    setattr(request.state, _CONTEXT_STATE, context)
    return context


async def _require_own_google_account(db: Database, context: StaffContext, subject: str) -> None:
    """Behind IAP, a session is usable only from one of its holder's own Google accounts
    (D-127): a stolen session token presented through someone else's IAP access is refused."""
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(AdminUser.primary_google_subject, AdminUser.secondary_google_subject).where(
                    AdminUser.id == context.admin_user_id
                )
            )
        ).one_or_none()
    if row is None or subject not in (row.primary_google_subject, row.secondary_google_subject):
        security_event("admin.iap_account_mismatch", staff_public_id=context.staff_public_id)
        raise AppError(ErrorCode.UNAUTHENTICATED)


async def staff_principal_id(request: Request) -> str:
    """``PrincipalResolver`` for idempotency on admin routes: the staff public ID."""
    return (await staff_context(request)).staff_public_id


async def _common(request: Request, context: StaffContext) -> StaffServices:
    services = staff_services(request)
    await services.rate_limiter.hit(
        "admin.api.staff",
        context.staff_public_id,
        limit=services.settings.admin_api_limit_per_staff_per_minute,
        window_seconds=60,
    )
    # CSRF defends a cookie the browser sends by itself; the Android header is never automatic.
    if request.method in UNSAFE_METHODS and context.client_type == "WEB":
        sessions.check_csrf(context, request.headers.get(CSRF_HEADER))
    return services


def require(
    capability: Capability, *, step_up: bool = False
) -> Callable[..., Awaitable[StaffPrincipal]]:
    async def dependency(request: Request) -> StaffPrincipal:
        context = await staff_context(request)
        services = await _common(request, context)
        db = database(request)
        async with db.transaction() as session:
            allowed = await has_capability(
                session,
                role=context.role,
                admin_user_id=context.admin_user_id,
                capability=capability,
            )
            if not allowed:
                await record_audit(
                    session,
                    actor=context.actor,
                    action="admin.access_denied",
                    resource_type="admin_capability",
                    resource_id=capability,
                )
        if not allowed:
            raise AppError(ErrorCode.FORBIDDEN)
        if step_up and not sessions.step_up_is_fresh(context, services):
            raise AppError(ErrorCode.STAFF_STEP_UP_REQUIRED)
        return StaffPrincipal(context.staff_public_id, frozenset({context.role}))  # type: ignore[arg-type]

    setattr(dependency, CAPABILITY_MARK, capability)
    setattr(dependency, STEP_UP_MARK, step_up)
    return dependency


def signed_in(*, step_up: bool = False) -> Callable[..., Awaitable[StaffContext]]:
    async def dependency(request: Request) -> StaffContext:
        context = await staff_context(request)
        services = await _common(request, context)
        if step_up and not sessions.step_up_is_fresh(context, services):
            raise AppError(ErrorCode.STAFF_STEP_UP_REQUIRED)
        return context

    setattr(dependency, SIGNED_IN_MARK, True)
    setattr(dependency, STEP_UP_MARK, step_up)
    return dependency


def client_ip(request: Request) -> str | None:
    # The address behind the trusted proxies (F1); only a rate-limit identity (hashed), never
    # stored. ``None`` when it cannot be resolved.
    return resolve_client_ip(request, staff_services(request).settings.trusted_proxy_hops)


async def public_flow(request: Request) -> StaffServices:
    services = staff_services(request)
    ip = client_ip(request)
    if ip is not None:
        # An unknown address is not one shared bucket (F1); the per-account limits still apply.
        await services.rate_limiter.hit(
            "admin.auth.ip",
            ip,
            limit=services.settings.admin_auth_limit_per_ip_per_hour,
            window_seconds=3600,
        )
    return services


setattr(public_flow, PUBLIC_MARK, True)

Principal = StaffPrincipal
