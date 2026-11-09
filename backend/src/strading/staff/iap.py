"""Identity-Aware Proxy in front of the admin API (D-013; owner D-127 item 4, findings F2, F3).

IAP stands in front of the admin host in every cloud environment (DEV, STAGING, prod) and lets
through only requests carrying a Google token for an account the owner granted access to. It
then adds ``X-Goog-IAP-JWT-Assertion``, an ES256 JWT that Google signs. The admin API verifies
it on **every** request except the health endpoints (internal probes do not pass through IAP):

* signature against Google's published IAP keys, algorithm ES256 only;
* issuer ``https://cloud.google.com/iap`` and the **exact** audience of this service or backend
  (``STRADING_ADMIN_IAP_AUDIENCE``), so a token for another IAP resource is refused;
* expiry and issue time, with a small clock-skew allowance.

The verified Google account is then bound to the staff member: a signed-in request must come
from one of that staff member's own Google accounts (``staff.sessions``), and the Google sign-in
step must use the same account IAP saw. IAP is a layer in front of the four D-082 factors, the
device key and the session; it replaces none of them. Local and test runs have no IAP.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

import jwt
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from strading.auth.security_log import security_event
from strading.core.envelope import error_response
from strading.core.errors import ErrorCode, default_message, status_for

IAP_HEADER: Final = "x-goog-iap-jwt-assertion"
IAP_ISSUER: Final = "https://cloud.google.com/iap"
IAP_JWKS_URL: Final = "https://www.gstatic.com/iap/verify/public_key-jwk"
IAP_SUBJECT_PREFIX: Final = "accounts.google.com:"
IAP_NOT_REQUIRED_ENVIRONMENTS: Final = frozenset({"local", "test"})
IAP_SCOPE_KEY: Final = "strading.iap_identity"
# Internal probes reach the service without IAP; they reveal nothing about staff data.
UNPROTECTED_PATHS: Final = frozenset({"/health/live", "/health/ready"})
_MAX_TOKEN_LENGTH: Final = 4096
_CLOCK_SKEW_SECONDS: Final = 30

KeyResolver = Callable[[str], Any]


class IapTokenError(Exception):
    """The IAP assertion is missing, malformed, expired, for another audience or forged."""


@dataclass(frozen=True, slots=True)
class IapIdentity:
    subject: str  # the Google account ID, without the ``accounts.google.com:`` prefix
    email: str


class IapVerifier:
    def __init__(self, *, audience: str, key_resolver: KeyResolver | None = None) -> None:
        self._audience = audience
        if key_resolver is None:
            client = jwt.PyJWKClient(IAP_JWKS_URL, cache_keys=True, lifespan=3600, timeout=5)

            def key_resolver(token: str) -> Any:
                return client.get_signing_key_from_jwt(token).key

        self._key_resolver = key_resolver

    async def verify(self, token: str | None) -> IapIdentity:
        if not token or len(token) > _MAX_TOKEN_LENGTH:
            raise IapTokenError("missing or oversized assertion")
        try:
            key = await asyncio.to_thread(self._key_resolver, token)
            claims = jwt.decode(
                token,
                key,
                algorithms=["ES256"],
                audience=self._audience,
                issuer=IAP_ISSUER,
                leeway=_CLOCK_SKEW_SECONDS,
                options={"require": ["iss", "aud", "sub", "iat", "exp"]},
            )
        except (jwt.PyJWTError, OSError) as exc:
            raise IapTokenError(type(exc).__name__) from None
        subject = claims.get("sub")
        email = claims.get("email")
        if (
            not isinstance(subject, str)
            or not subject.startswith(IAP_SUBJECT_PREFIX)
            or not 0 < len(subject) - len(IAP_SUBJECT_PREFIX) <= 128
            or not isinstance(email, str)
            or "@" not in email
        ):
            # Only Google accounts are ever admitted; service identities have no business here.
            raise IapTokenError("not a Google account")
        return IapIdentity(
            subject=subject.removeprefix(IAP_SUBJECT_PREFIX), email=email.strip().lower()
        )


def iap_identity(scope: Scope) -> IapIdentity | None:
    """The identity the middleware verified for this request (``None`` where IAP is absent)."""
    value = scope.get(IAP_SCOPE_KEY)
    return value if isinstance(value, IapIdentity) else None


class IapMiddleware:
    """Refuses every admin request without a valid IAP assertion (cloud environments only).

    ``verifier`` is ``None`` when IAP is required but not configured: then every request is
    refused with ``503`` (fail closed), never let through."""

    def __init__(self, app: ASGIApp, *, required: bool, verifier: IapVerifier | None) -> None:
        self.app = app
        self.required = required
        self.verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.required or scope["path"] in UNPROTECTED_PATHS:
            await self.app(scope, receive, send)
            return
        if self.verifier is None:
            code = ErrorCode.SERVICE_UNAVAILABLE
            response = error_response(
                status_code=status_for(code), code=code, message=default_message(code)
            )
            await response(scope, receive, send)
            return
        try:
            identity = await self.verifier.verify(Headers(scope=scope).get(IAP_HEADER))
        except IapTokenError as exc:
            security_event("admin.iap_rejected", reason=str(exc))
            code = ErrorCode.UNAUTHENTICATED
            response = error_response(
                status_code=status_for(code), code=code, message=default_message(code)
            )
            await response(scope, receive, send)
            return
        scope[IAP_SCOPE_KEY] = identity
        await self.app(scope, receive, send)
