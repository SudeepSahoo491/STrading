"""The public customer website's API (owner D-131 as amended by D-133): ``/v1/web/auth/*``.

The browser proves the phone with Google/Firebase Phone Authentication (the official web SDK,
reCAPTCHA app verification) and sends only the Firebase ID token; the backend verifies it like
the app's. These routes never issue a session or set a cookie, carry no Play Integrity token
(a browser has none) and are rate limited per IP and per phone. There is no password-reset
route other than the owner's phone-code recovery with a hold (Q-072). The customer app is
unchanged: it signs in with the phone code (D-044).
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from strading.api.routes.auth import _no_store, client_ip
from strading.api.routes.schemas import SECRET_MAX, error_responses
from strading.auth.dependencies import auth_service, auth_services
from strading.auth.service import AuthService
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.customer_auth.passwords import MAX_LENGTH
from strading.customer_auth.service import CustomerWebService
from strading.db.models.identity import USERNAME_PATTERN
from strading.referrals.attribution import OFFER_TOKEN_PATTERN
from strading.referrals.views import ReferralPreviewOut

router = APIRouter(prefix="/v1/web/auth", tags=["website"])

_ERRORS = error_responses(401, 409, 422, 429, 503)
Password = Annotated[str, Field(min_length=1, max_length=MAX_LENGTH)]
FirebaseToken = Annotated[str, Field(min_length=1, max_length=4096)]


def web_service(
    request: Request, auth: Annotated[AuthService, Depends(auth_service)]
) -> CustomerWebService:
    return CustomerWebService(request.app.state.db, auth, auth_services(request))


Service = Annotated[CustomerWebService, Depends(web_service)]


class FirebaseWebConfigOut(StrictModel):
    """The existing Firebase project's public web configuration (not secrets)."""

    api_key: str
    auth_domain: str
    project_id: str
    app_id: str | None


class WebConfigOut(StrictModel):
    firebase: FirebaseWebConfigOut | None
    app_download_url: str | None


class VerifyPhoneIn(StrictModel):
    firebase_id_token: FirebaseToken


class SignupTicketOut(StrictModel):
    signup_ticket: str
    signup_ticket_expires_in: int


class WebReferralIn(StrictModel):
    signup_ticket: str = Field(min_length=1, max_length=SECRET_MAX)
    # The code from the referrer's link (/r/<code>); validated here, never trusted.
    referral_code: str = Field(min_length=1, max_length=40)


class WebRegisterIn(StrictModel):
    signup_ticket: str = Field(min_length=1, max_length=SECRET_MAX)
    # D-043: required, unique, permanent.
    username: str = Field(pattern=USERNAME_PATTERN)
    password: Password
    password_confirmation: Password
    # D-069: only when the customer confirmed the referral the preview showed.
    referral_confirmation: str | None = Field(default=None, pattern=OFFER_TOKEN_PATTERN)


class RegisteredOut(StrictModel):
    registered: Literal[True] = True
    app_download_url: str | None


class WebSignInIn(StrictModel):
    firebase_id_token: FirebaseToken
    password: Password


class WebSignedInOut(StrictModel):
    verified: Literal[True] = True
    app_download_url: str | None


@router.get("/config", response_model=SuccessEnvelope[WebConfigOut])
async def config(request: Request) -> SuccessEnvelope[WebConfigOut]:
    """What the page needs to start Firebase Phone Authentication, and the app download."""
    settings = request.app.state.settings
    firebase = None
    if (
        settings.public_site_firebase_api_key
        and settings.public_site_firebase_auth_domain
        and settings.firebase_project_id
    ):
        firebase = FirebaseWebConfigOut(
            api_key=settings.public_site_firebase_api_key,
            auth_domain=settings.public_site_firebase_auth_domain,
            project_id=settings.firebase_project_id,
            app_id=settings.public_site_firebase_app_id,
        )
    return success(
        WebConfigOut(firebase=firebase, app_download_url=settings.customer_apk_download_url)
    )


@router.post(
    "/register/verify-phone", response_model=SuccessEnvelope[SignupTicketOut], responses=_ERRORS
)
async def verify_phone_for_registration(
    body: VerifyPhoneIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[SignupTicketOut]:
    """A Firebase-verified phone with no account gets a single-use sign-up ticket."""
    ticket = await service.registration_ticket(
        firebase_id_token=body.firebase_id_token, ip=client_ip(request)
    )
    _no_store(response)
    return success(
        SignupTicketOut(signup_ticket=ticket.ticket, signup_ticket_expires_in=ticket.expires_in)
    )


@router.post(
    "/referral-preview", response_model=SuccessEnvelope[ReferralPreviewOut], responses=_ERRORS
)
async def referral_preview(
    body: WebReferralIn,
    request: Request,
    response: Response,
    auth: Annotated[AuthService, Depends(auth_service)],
) -> SuccessEnvelope[ReferralPreviewOut]:
    """The masked referrer for the code in the referral link, bound to this sign-up ticket
    (D-069). Records nothing until the customer confirms and registers."""
    result = await auth.referral_preview(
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
    "/register", status_code=201, response_model=SuccessEnvelope[RegisteredOut], responses=_ERRORS
)
async def register(
    body: WebRegisterIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[RegisteredOut]:
    """Create the account (only for a phone with none). No session is issued."""
    await service.register(
        signup_ticket=body.signup_ticket,
        username=body.username,
        password=body.password,
        password_confirmation=body.password_confirmation,
        referral_confirmation=body.referral_confirmation,
        ip=client_ip(request),
    )
    _no_store(response)
    return success(
        RegisteredOut(app_download_url=request.app.state.settings.customer_apk_download_url)
    )


@router.post("/sign-in", response_model=SuccessEnvelope[WebSignedInOut], responses=_ERRORS)
async def sign_in(
    body: WebSignInIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[WebSignedInOut]:
    """A Firebase-verified phone and the website password; then the app download."""
    await service.sign_in(
        firebase_id_token=body.firebase_id_token, password=body.password, ip=client_ip(request)
    )
    _no_store(response)
    return success(
        WebSignedInOut(app_download_url=request.app.state.settings.customer_apk_download_url)
    )


class WebRecoverIn(StrictModel):
    firebase_id_token: FirebaseToken
    password: Password
    password_confirmation: Password


class WebRecoveredOut(StrictModel):
    recovered: Literal[True] = True
    # Payment destinations cannot change for this many hours (the recovery hold).
    hold_hours: int


class PhoneCheckIn(StrictModel):
    phone: Annotated[str, Field(min_length=1, max_length=32)]


class PhoneCheckOut(StrictModel):
    registered: Literal[True] = True


@router.post(
    "/phone-check",
    response_model=SuccessEnvelope[PhoneCheckOut],
    responses=error_responses(404, 422, 429, 503),
)
async def check_phone_has_account(
    body: PhoneCheckIn,
    request: Request,
    response: Response,
    auth: Annotated[AuthService, Depends(auth_service)],
) -> SuccessEnvelope[PhoneCheckOut]:
    """Owner D-143: website sign-in and "Forgot password" first confirm that an account uses
    this number, so no code is sent to a number without one. ``404 PHONE_NOT_REGISTERED``
    otherwise. Limited per IP and per phone."""
    await auth.require_registered_phone(body.phone, ip=client_ip(request))
    _no_store(response)
    return success(PhoneCheckOut())


@router.post(
    "/password/recover", response_model=SuccessEnvelope[WebRecoveredOut], responses=_ERRORS
)
async def recover_password(
    body: WebRecoverIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[WebRecoveredOut]:
    """Owner decision Q-072: a freshly verified phone code replaces an existing website password.
    Limited per IP and per phone, audited, announced in the Message Box, and followed by a hold
    on the account's payment destinations. A phone code alone is weaker than multi-factor
    recovery (phone numbers are reassigned); the hold and the notice limit the damage."""
    hold_hours = await service.recover_password(
        firebase_id_token=body.firebase_id_token,
        password=body.password,
        password_confirmation=body.password_confirmation,
        ip=client_ip(request),
    )
    _no_store(response)
    return success(WebRecoveredOut(hold_hours=hold_hours))
