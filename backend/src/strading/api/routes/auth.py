"""``/v1/auth``: sign-in, sign-up, sessions and step-up (PDF §3, §48; D-005, D-042, D-043).

Public (no bearer token): ``start``, ``verify``, ``register`` and ``refresh``. Each is rate
limited, and all but ``start`` need a passing Play Integrity verdict (``start`` too).
Everything else requires a valid access token for a live session.

There is no password endpoint: consumer authentication is OTP-only in V1 (D-044).
Responses that carry tokens are never cached (``Cache-Control: no-store``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from strading.api.routes.schemas import (
    AccountOut,
    CapabilitiesOut,
    DocumentOut,
    ReferralPreviewIn,
    RefreshIn,
    RegisterIn,
    RegistrationRequiredOut,
    SessionOut,
    SessionsOut,
    SignedInOut,
    StartIn,
    StartOut,
    StatusOut,
    StepUpIn,
    StepUpOut,
    TokensOut,
    VerifyIn,
    VerifyOut,
    error_responses,
)
from strading.auth.dependencies import (
    READ_LIMIT,
    REFRESH_IP_LIMIT,
    CurrentAuth,
    EnrolledProof,
    IntegrityCheck,
    RefreshProof,
    SessionIntegrity,
    SignInProof,
    auth_service,
)
from strading.auth.service import (
    AccountSummary,
    AuthService,
    ClientInfo,
    RegistrationRequired,
    SignedIn,
    TokenBundle,
)
from strading.core.client_ip import client_ip as resolve_client_ip
from strading.core.envelope import SuccessEnvelope, success
from strading.referrals.views import ReferralPreviewOut

router = APIRouter(prefix="/v1/auth", tags=["auth"])

Service = Annotated[AuthService, Depends(auth_service)]
_PUBLIC_ERRORS = error_responses(401, 403, 409, 429, 503)
_SESSION_ERRORS = error_responses(401, 404, 503)


def client_ip(request: Request) -> str | None:
    """The caller's address behind the trusted proxies, or ``None`` (F1)."""
    return resolve_client_ip(request, request.app.state.settings.trusted_proxy_hops)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def account_out(summary: AccountSummary) -> AccountOut:
    return AccountOut(
        public_id=summary.public_id,
        username=summary.username,
        phone_last4=summary.phone_last4,
        status=summary.status,
        capabilities=CapabilitiesOut(**summary.capabilities),
        terms_required=[
            DocumentOut(document_type=d.document_type, version=d.version)
            for d in summary.terms_required
        ],
        behaviour_points_display=summary.behaviour_points_display,
    )


def _tokens_out(tokens: TokenBundle) -> TokensOut:
    return TokensOut(
        access_token=tokens.access_token,
        access_token_expires_in=tokens.access_token_expires_in,
        refresh_token=tokens.refresh_token,
        refresh_token_expires_in=tokens.refresh_token_expires_in,
    )


def _signed_in(result: SignedIn) -> SignedInOut:
    return SignedInOut(tokens=_tokens_out(result.tokens), user=account_out(result.user))


@router.post("/start", response_model=SuccessEnvelope[StartOut], responses=_PUBLIC_ERRORS)
async def start(
    body: StartIn,
    request: Request,
    response: Response,
    service: Service,
    _: IntegrityCheck,
    _key: EnrolledProof,
) -> SuccessEnvelope[StartOut]:
    """Begin phone sign-in. The answer is identical whether or not the phone has an account."""
    nonce, expires_in = await service.start(body.phone, ip=client_ip(request))
    _no_store(response)
    return success(StartOut(nonce=nonce, expires_in_seconds=expires_in))


@router.post("/verify", response_model=SuccessEnvelope[VerifyOut], responses=_PUBLIC_ERRORS)
async def verify(
    body: VerifyIn,
    request: Request,
    response: Response,
    service: Service,
    verdict: IntegrityCheck,
    device_key: SignInProof,
) -> SuccessEnvelope[SignedInOut | RegistrationRequiredOut]:
    """Exchange a Firebase ID token for a session, or a sign-up ticket for a new phone."""
    result = await service.verify(
        firebase_id_token=body.firebase_id_token,
        nonce=body.nonce,
        client=ClientInfo(
            body.client.installation_id,
            body.client.platform,
            body.client.app_version,
            client_ip(request),
        ),
        verdict=verdict,
        device_key=device_key,
    )
    _no_store(response)
    if isinstance(result, RegistrationRequired):
        return success(
            RegistrationRequiredOut(
                signup_ticket=result.signup_ticket, signup_ticket_expires_in=result.expires_in
            )
        )
    return success(_signed_in(result))


@router.post(
    "/register",
    status_code=201,
    response_model=SuccessEnvelope[SignedInOut],
    responses=_PUBLIC_ERRORS,
)
async def register(
    body: RegisterIn,
    request: Request,
    response: Response,
    service: Service,
    verdict: IntegrityCheck,
    device_key: SignInProof,
) -> SuccessEnvelope[SignedInOut]:
    """Create the account for a verified new phone, with its required, permanent username."""
    result = await service.register(
        signup_ticket=body.signup_ticket,
        username=body.username,
        client=ClientInfo(
            body.client.installation_id,
            body.client.platform,
            body.client.app_version,
            client_ip(request),
        ),
        verdict=verdict,
        referral_confirmation=body.referral_confirmation,
        device_key=device_key,
    )
    _no_store(response)
    return success(_signed_in(result))


@router.post(
    "/referral-preview",
    response_model=SuccessEnvelope[ReferralPreviewOut],
    responses=_PUBLIC_ERRORS,
)
async def referral_preview(
    body: ReferralPreviewIn,
    request: Request,
    response: Response,
    service: Service,
    _: IntegrityCheck,
    _key: EnrolledProof,
) -> SuccessEnvelope[ReferralPreviewOut]:
    """Resolve the code a referrer's App Link carried, for the confirmation screen (D-069).
    Needs the sign-up ticket of a phone that just passed OTP; records nothing until the user
    confirms and registers."""
    result = await service.referral_preview(
        signup_ticket=body.signup_ticket, referral_code=body.referral_code, ip=client_ip(request)
    )
    _no_store(response)
    return success(
        ReferralPreviewOut(
            referrer_display=result.referrer_display,
            referral_confirmation=result.confirmation_token,
            expires_at=result.expires_at,
        )
    )


@router.post(
    "/refresh",
    response_model=SuccessEnvelope[TokensOut],
    responses=_PUBLIC_ERRORS,
    dependencies=[REFRESH_IP_LIMIT],
)
async def refresh(
    body: RefreshIn,
    request: Request,
    response: Response,
    service: Service,
    _: SessionIntegrity,
    device_key: RefreshProof,
) -> SuccessEnvelope[TokensOut]:
    """Rotate the refresh token (30 days from each rotation). Reusing an old one ends the
    whole session; a failed integrity verdict revokes it (B5). Rate limited per IP address
    (B6): over the limit the answer is `429 RATE_LIMITED` with `retry_after_seconds`, before
    any token is read, so the presented refresh token stays valid. The request must prove
    possession of the device key the session was opened with (D-139)."""
    tokens = await service.refresh(body.refresh_token, ip=client_ip(request), device_key=device_key)
    _no_store(response)
    return success(_tokens_out(tokens))


@router.post("/logout", response_model=SuccessEnvelope[StatusOut], responses=_SESSION_ERRORS)
async def logout(
    request: Request, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[StatusOut]:
    await service.logout(auth, ip=client_ip(request))
    return success(StatusOut(status="signed_out"))


@router.get(
    "/sessions",
    response_model=SuccessEnvelope[SessionsOut],
    responses=_SESSION_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_sessions(auth: CurrentAuth, service: Service) -> SuccessEnvelope[SessionsOut]:
    sessions = await service.list_sessions(auth)
    return success(
        SessionsOut(
            sessions=[
                SessionOut(
                    session_id=s.session_id,
                    platform=s.platform,
                    app_version=s.app_version,
                    created_at=s.created_at,
                    last_seen_at=s.last_seen_at,
                    current=s.current,
                )
                for s in sessions
            ]
        )
    )


@router.delete(
    "/sessions/{session_id}", response_model=SuccessEnvelope[StatusOut], responses=_SESSION_ERRORS
)
async def revoke_session(
    session_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[StatusOut]:
    await service.revoke_session(auth, session_id[:64])
    return success(StatusOut(status="revoked"))


@router.post(
    "/step-up",
    response_model=SuccessEnvelope[StepUpOut],
    responses=error_responses(401, 403, 429, 503),
)
async def step_up(
    body: StepUpIn, auth: CurrentAuth, service: Service, _: SessionIntegrity
) -> SuccessEnvelope[StepUpOut]:
    """Prove a fresh OTP for sensitive actions (§48). Valid for a few minutes on this session.
    A failed integrity verdict revokes the session (B5)."""
    valid_until = await service.step_up(auth, firebase_id_token=body.firebase_id_token)
    return success(StepUpOut(step_up_valid_until=valid_until))
