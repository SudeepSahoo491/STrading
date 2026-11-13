"""Firebase ID-token verification (PDF §2, §3; D-005).

Firebase proves that the caller controls a phone number: the app completes the OTP with the
Firebase SDK and sends the resulting ID token. The backend verifies the token itself and
takes the phone number **only** from the verified token.

* ``FirebaseTokenVerifier`` (all real environments): RS256 signature against Google's public
  ``securetoken`` keys (fetched over HTTPS and cached, no credentials needed), then the
  claim checks below.
* ``EmulatorTokenVerifier`` (``local``/``test`` only): the Firebase Auth emulator issues
  **unsigned** tokens (``alg: none``). They are accepted only when settings allow emulators,
  which settings refuse outside local/test (D-038). The same claim checks apply.

Claim checks (Firebase's documented rules): issuer
``https://securetoken.google.com/<project>``, audience ``<project>``, non-empty ``sub`` of at
most 128 characters, ``exp`` in the future, ``iat`` and ``auth_time`` not in the future,
sign-in provider ``phone`` and a ``phone_number`` claim.

**Google accounts for staff (P10, owner D-082).** The Super Admin's trusted Gmail accounts are
proven with Google OAuth/OIDC through Firebase Auth's Google provider: the admin web signs in with
Google and sends the resulting Firebase ID token, and ``verify_google`` applies the same checks
with sign-in provider ``google.com``, the Google account ID from ``firebase.identities`` and a
verified ``@gmail.com`` address. STrading never sees a Google password (D-082 item 4).

Not yet done: checking whether Firebase has revoked the user's tokens or disabled the user.
That needs Admin API credentials through workload identity, which arrive with the cloud
setup (P12, tracked in D-045). Until then, backend sessions remain the authority for
revocation (D-005).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol

import jwt

GOOGLE_JWKS_URL: Final = (
    "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
)
_CLOCK_SKEW_SECONDS: Final = 60
_MAX_TOKEN_LENGTH: Final = 4096
_MAX_SUBJECT_LENGTH: Final = 128

Clock = Callable[[], datetime]
KeyResolver = Callable[[str], Any]


class IdentityTokenError(Exception):
    """The ID token is not a valid, current phone-auth token for this project."""


@dataclass(frozen=True, slots=True)
class VerifiedPhoneIdentity:
    subject: str  # Firebase UID
    phone_number: str  # as asserted by Firebase; the caller still normalizes it
    auth_time: datetime  # when the user last completed an OTP


@dataclass(frozen=True, slots=True)
class VerifiedGoogleIdentity:
    subject: str  # the Google account ID (stable; the email address may change)
    email: str  # verified, lower-case Gmail address
    auth_time: datetime


class IdentityTokenVerifier(Protocol):
    async def verify(self, token: str) -> VerifiedPhoneIdentity: ...


class GoogleTokenVerifier(Protocol):
    async def verify_google(self, token: str) -> VerifiedGoogleIdentity: ...


# D-082: the trusted accounts are Gmail accounts.
GMAIL_DOMAINS: Final = frozenset({"gmail.com", "googlemail.com"})


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp(claims: dict[str, Any], name: str) -> datetime:
    value = claims.get(name)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise IdentityTokenError(f"Missing or invalid '{name}' claim.")
    return datetime.fromtimestamp(value, tz=UTC)


def _validate_common(
    claims: dict[str, Any], *, project_id: str, now: datetime
) -> tuple[str, datetime, dict[str, Any]]:
    if claims.get("iss") != f"https://securetoken.google.com/{project_id}":
        raise IdentityTokenError("Unexpected issuer.")
    if claims.get("aud") != project_id:
        raise IdentityTokenError("Unexpected audience.")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not 0 < len(subject) <= _MAX_SUBJECT_LENGTH:
        raise IdentityTokenError("Invalid subject.")
    now_ts = now.timestamp()
    if _timestamp(claims, "exp").timestamp() <= now_ts:
        raise IdentityTokenError("Token expired.")
    if _timestamp(claims, "iat").timestamp() > now_ts + _CLOCK_SKEW_SECONDS:
        raise IdentityTokenError("Token issued in the future.")
    auth_time = _timestamp(claims, "auth_time")
    if auth_time.timestamp() > now_ts + _CLOCK_SKEW_SECONDS:
        raise IdentityTokenError("Authentication time in the future.")
    firebase = claims.get("firebase")
    if not isinstance(firebase, dict):
        raise IdentityTokenError("Missing sign-in details.")
    return subject, auth_time, firebase


def validate_claims(
    claims: dict[str, Any], *, project_id: str, now: datetime
) -> VerifiedPhoneIdentity:
    subject, auth_time, firebase = _validate_common(claims, project_id=project_id, now=now)
    if firebase.get("sign_in_provider") != "phone":
        raise IdentityTokenError("Not a phone sign-in.")
    phone = claims.get("phone_number")
    if not isinstance(phone, str) or not phone:
        raise IdentityTokenError("No phone number in token.")
    return VerifiedPhoneIdentity(subject=subject, phone_number=phone, auth_time=auth_time)


def validate_google_claims(
    claims: dict[str, Any], *, project_id: str, now: datetime
) -> VerifiedGoogleIdentity:
    """A Google sign-in with a verified Gmail address (D-082)."""
    _, auth_time, firebase = _validate_common(claims, project_id=project_id, now=now)
    if firebase.get("sign_in_provider") != "google.com":
        raise IdentityTokenError("Not a Google sign-in.")
    identities = firebase.get("identities")
    google_ids = identities.get("google.com") if isinstance(identities, dict) else None
    if (
        not isinstance(google_ids, list)
        or len(google_ids) != 1
        or not isinstance(google_ids[0], str)
        or not 0 < len(google_ids[0]) <= _MAX_SUBJECT_LENGTH
    ):
        raise IdentityTokenError("No Google account in token.")
    email = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(email, str):
        raise IdentityTokenError("The Google account has no verified email address.")
    email = email.strip().lower()
    local, _, domain = email.partition("@")
    if not local or len(email) > 254 or domain not in GMAIL_DOMAINS:
        raise IdentityTokenError("Not a Gmail account.")
    return VerifiedGoogleIdentity(subject=google_ids[0], email=email, auth_time=auth_time)


def _b64_json(segment: str) -> dict[str, Any]:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (binascii.Error, ValueError):
        raise IdentityTokenError("Malformed token.") from None
    if not isinstance(decoded, dict):
        raise IdentityTokenError("Malformed token.")
    return decoded


class EmulatorTokenVerifier:
    """Accepts the Firebase Auth emulator's unsigned tokens. Local and test only."""

    def __init__(self, *, project_id: str, allowed: bool, clock: Clock = _utc_now) -> None:
        if not allowed:
            raise ValueError("The Firebase Auth emulator is only allowed in local and test.")
        self._project_id = project_id
        self._clock = clock

    def _claims(self, token: str) -> dict[str, Any]:
        if len(token) > _MAX_TOKEN_LENGTH or token.count(".") != 2:
            raise IdentityTokenError("Malformed token.")
        header_segment, payload_segment, _ = token.split(".")
        if _b64_json(header_segment).get("alg") != "none":
            raise IdentityTokenError("Emulator tokens are unsigned.")
        return _b64_json(payload_segment)

    async def verify(self, token: str) -> VerifiedPhoneIdentity:
        return validate_claims(self._claims(token), project_id=self._project_id, now=self._clock())

    async def verify_google(self, token: str) -> VerifiedGoogleIdentity:
        return validate_google_claims(
            self._claims(token), project_id=self._project_id, now=self._clock()
        )


class FirebaseTokenVerifier:
    """Verifies production Firebase ID tokens against Google's published keys."""

    def __init__(
        self,
        *,
        project_id: str,
        key_resolver: KeyResolver | None = None,
        clock: Clock = _utc_now,
    ) -> None:
        self._project_id = project_id
        self._clock = clock
        if key_resolver is None:
            client = jwt.PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True, lifespan=3600, timeout=5)

            def key_resolver(token: str) -> Any:
                return client.get_signing_key_from_jwt(token).key

        self._key_resolver = key_resolver

    async def _claims(self, token: str) -> dict[str, Any]:
        if len(token) > _MAX_TOKEN_LENGTH:
            raise IdentityTokenError("Malformed token.")
        try:
            # Key lookup may fetch Google's key set over the network: keep it off the loop.
            key = await asyncio.to_thread(self._key_resolver, token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._project_id,
                issuer=f"https://securetoken.google.com/{self._project_id}",
                leeway=_CLOCK_SKEW_SECONDS,
                options={"require": ["iss", "aud", "sub", "iat", "exp", "auth_time"]},
            )
        except (jwt.PyJWTError, OSError) as exc:
            raise IdentityTokenError("Invalid ID token.") from exc
        return dict(claims)

    async def verify(self, token: str) -> VerifiedPhoneIdentity:
        claims = await self._claims(token)
        return validate_claims(claims, project_id=self._project_id, now=self._clock())

    async def verify_google(self, token: str) -> VerifiedGoogleIdentity:
        claims = await self._claims(token)
        return validate_google_claims(claims, project_id=self._project_id, now=self._clock())
