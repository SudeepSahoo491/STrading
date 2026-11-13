"""Request and response models for identity, sessions and account endpoints (P3).

Every request model rejects unknown fields (``StrictModel``), so clients cannot smuggle in
statuses, roles, capabilities or IDs (mass assignment, §50).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import Field

from strading.auth.capabilities import DOCUMENT_VERSION_PATTERN, DocumentType
from strading.core.envelope import ErrorEnvelope, StrictModel
from strading.db.models.identity import USERNAME_PATTERN
from strading.referrals.attribution import OFFER_TOKEN_PATTERN

SECRET_MAX = 128


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorEnvelope} for status in statuses}


class ClientIn(StrictModel):
    """Self-reported app installation, used for the session list and device signals only."""

    installation_id: uuid.UUID
    platform: Literal["ANDROID"]
    app_version: str = Field(pattern=r"^[0-9A-Za-z.+-]{1,32}$")


class StartIn(StrictModel):
    phone: str = Field(min_length=4, max_length=32)


class StartOut(StrictModel):
    nonce: str
    expires_in_seconds: int


class VerifyIn(StrictModel):
    firebase_id_token: str = Field(min_length=1, max_length=4096)
    nonce: str = Field(min_length=1, max_length=SECRET_MAX)
    client: ClientIn


class RegisterIn(StrictModel):
    signup_ticket: str = Field(min_length=1, max_length=SECRET_MAX)
    # D-043: 3–30 ASCII letters, digits or underscore, starting with a letter. Immutable.
    username: str = Field(pattern=USERNAME_PATTERN)
    client: ClientIn
    # D-069: sent only when the user tapped "Confirm referral" on the screen that
    # /v1/auth/referral-preview filled in. There is no referral-code field (no manual entry).
    referral_confirmation: str | None = Field(default=None, pattern=OFFER_TOKEN_PATTERN)


class ReferralPreviewIn(StrictModel):
    signup_ticket: str = Field(min_length=1, max_length=SECRET_MAX)
    # The code the referrer's App Link carried (never typed by the user).
    referral_code: str = Field(min_length=1, max_length=40)


class RefreshIn(StrictModel):
    refresh_token: str = Field(min_length=1, max_length=SECRET_MAX)


class StepUpIn(StrictModel):
    firebase_id_token: str = Field(min_length=1, max_length=4096)


class ConsentIn(StrictModel):
    document_type: DocumentType
    version: str = Field(pattern=DOCUMENT_VERSION_PATTERN)


class TokensOut(StrictModel):
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - a scheme name, not a secret
    access_token: str
    access_token_expires_in: int
    refresh_token: str
    # Null: the refresh token has no time-based expiry (D-099).
    refresh_token_expires_in: int | None


class DocumentOut(StrictModel):
    document_type: str
    version: str


class CapabilitiesOut(StrictModel):
    can_buy: bool
    can_sell: bool
    can_create: bool


class AccountOut(StrictModel):
    public_id: str
    username: str
    phone_last4: str
    status: str
    capabilities: CapabilitiesOut
    terms_required: list[DocumentOut]
    behaviour_points_display: str


class SignedInOut(StrictModel):
    outcome: Literal["SIGNED_IN"] = "SIGNED_IN"
    tokens: TokensOut
    user: AccountOut


class RegistrationRequiredOut(StrictModel):
    outcome: Literal["REGISTRATION_REQUIRED"] = "REGISTRATION_REQUIRED"
    signup_ticket: str
    signup_ticket_expires_in: int


VerifyOut = Annotated[SignedInOut | RegistrationRequiredOut, Field(discriminator="outcome")]


class SessionOut(StrictModel):
    session_id: str
    platform: str
    app_version: str
    created_at: datetime
    last_seen_at: datetime
    current: bool


class SessionsOut(StrictModel):
    sessions: list[SessionOut]


class StatusOut(StrictModel):
    status: Literal["signed_out", "revoked"]


class StepUpOut(StrictModel):
    step_up_valid_until: datetime
