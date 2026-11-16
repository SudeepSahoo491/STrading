"""FastAPI dependencies: authentication, authorization gates and Play Integrity (PDF §4, §48).

* ``CurrentAuth``: requires ``Authorization: Bearer <access token>``. The token is verified
  and its session and user are re-read from the database on every request, so logout,
  revocation and deleted accounts take effect immediately (D-005).
* ``authenticated_principal``: the idempotency ``PrincipalResolver`` for money, entitlement
  and evidence endpoints (P6 onward). It returns the caller's public user ID.
* ``READ_LIMIT``: the per-user read limit (``api.read.user``, owner Q-061) on authenticated
  consumer GET routes.
* ``REFRESH_IP_LIMIT``: the per-IP limit on ``/v1/auth/refresh`` (``auth.refresh.ip``, B6).
* ``require_capability(name)``: the D-031 gate. Non-active accounts get
  ``ACCOUNT_RESTRICTED``, missing terms get ``TERMS_NOT_ACCEPTED`` (§0A).
* ``require_step_up``: a fresh OTP re-authentication within the configured window (§48).
* ``IntegrityCheck``: a passing Play Integrity verdict from ``X-Integrity-Token``.
* Proof of possession of the attested device key (D-139): every bearer request proves the
  session's key (``authenticate_request``); sign-in proves the installation's key
  (``SignInProof``), refresh proves the key its session was opened with (``RefreshProof``) and
  the pre-session calls prove any registered key (``EnrolledProof``). In ``play`` mode a proof
  is mandatory; in ``stub`` mode it is checked when present or when the session has a key.

Roles and capabilities never come from the token or the request body (§4).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from strading.auth.capabilities import Capability
from strading.auth.context import AuthContext
from strading.auth.device_keys import DeviceKeyService, ProvenKey, key_required
from strading.auth.integrity import IntegrityVerdict
from strading.auth.play_integrity import request_hash
from strading.auth.security_log import security_event
from strading.auth.service import AuthService, require_integrity
from strading.auth.services import AuthServices
from strading.core.client_ip import client_ip
from strading.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

INTEGRITY_HEADER = "X-Integrity-Token"
_AUTH_STATE = "auth_context"

# Documents the bearer scheme in OpenAPI; missing or malformed headers are handled below.
_bearer = HTTPBearer(auto_error=False, description="Backend-issued access token (D-005).")


def auth_services(request: Request) -> AuthServices:
    services: AuthServices | None = getattr(request.app.state, "auth_services", None)
    if services is None or getattr(request.app.state, "db", None) is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return services


def auth_service(request: Request) -> AuthService:
    return AuthService(request.app.state.db, auth_services(request))


def _bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > 4096:
        raise AppError(ErrorCode.UNAUTHENTICATED)
    return token


async def authenticate_request(request: Request) -> AuthContext:
    cached: AuthContext | None = getattr(request.state, _AUTH_STATE, None)
    if cached is not None:
        return cached
    context = await auth_service(request).authenticate(_bearer_token(request))
    await _prove_session_key(request, context)
    setattr(request.state, _AUTH_STATE, context)
    return context


async def _prove_session_key(request: Request, context: AuthContext) -> None:
    """D-139: the request must carry a valid proof for the session's device key."""
    services = auth_services(request)
    proof = DeviceKeyService.proof_from(request)
    if proof is None:
        if services.device_proof_required or context.device_key_id is not None:
            security_event("device.proof_rejected", reason="proof_missing")
            raise key_required()
        return
    await DeviceKeyService(request.app.state.db, services).prove(
        request, proof, key_db_id=context.device_key_id
    )


async def _binding(request: Request) -> str:
    """The request hash a Play Integrity token must carry for this request."""
    return request_hash(request.method, request.url.path, await request.body())


async def _installation_from_body(request: Request) -> uuid.UUID | None:
    with suppress(ValueError, TypeError, UnicodeDecodeError):
        body = await request.json()
        client = body.get("client") if isinstance(body, dict) else None
        if isinstance(client, dict) and isinstance(client.get("installation_id"), str):
            return uuid.UUID(client["installation_id"])
    return None


async def _optional_proof(
    request: Request, *, installation_id: uuid.UUID | None = None
) -> ProvenKey | None:
    services = auth_services(request)
    proof = DeviceKeyService.proof_from(request)
    if proof is None:
        if services.device_proof_required:
            security_event("device.proof_rejected", reason="proof_missing")
            raise key_required()
        return None
    return await DeviceKeyService(request.app.state.db, services).prove(
        request, proof, installation_id=installation_id
    )


async def _enrolled_proof(request: Request) -> ProvenKey | None:
    """Pre-session calls (``start``, ``referral-preview``): any registered, unrevoked key."""
    return await _optional_proof(request)


async def _sign_in_proof(request: Request) -> ProvenKey | None:
    """``verify`` and ``register``: the key registered for ``client.installation_id``."""
    installation_id = await _installation_from_body(request)
    if installation_id is None:
        # The body is validated after dependencies; a missing client block becomes a 422 there.
        return (
            await _optional_proof(request)
            if not auth_services(request).device_proof_required
            else None
        )
    return await _optional_proof(request, installation_id=installation_id)


async def _refresh_proof(request: Request) -> ProvenKey | None:
    """``refresh``: the service checks the key against the token's session."""
    return await _optional_proof(request)


EnrolledProof = Annotated[ProvenKey | None, Depends(_enrolled_proof)]
SignInProof = Annotated[ProvenKey | None, Depends(_sign_in_proof)]
RefreshProof = Annotated[ProvenKey | None, Depends(_refresh_proof)]


async def _current_auth(
    request: Request,
    _credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> AuthContext:
    return await authenticate_request(request)


CurrentAuth = Annotated[AuthContext, Depends(_current_auth)]

READ_BUCKET = "api.read.user"


async def enforce_read_limit(request: Request, auth: CurrentAuth) -> None:
    """The per-user read limit (owner, Q-061): every authenticated consumer GET counts against
    one bucket keyed by the caller's public user ID, never by the requested resource ID, so a
    client cannot reset it by changing the ID in the URL. It runs after authentication and
    before any authorization or object lookup, so a ``429`` never depends on whether an object
    exists. It reuses the shared limiter (Redis, failing closed with ``503``)."""
    services = auth_services(request)
    await services.rate_limiter.hit(
        READ_BUCKET,
        auth.user_public_id,
        limit=services.settings.api_read_limit_per_user,
        window_seconds=services.settings.api_read_window_seconds,
    )


# Added to each authenticated consumer GET route's ``dependencies`` (one dependency for all).
READ_LIMIT = Depends(enforce_read_limit)

REFRESH_IP_BUCKET = "auth.refresh.ip"


async def enforce_refresh_ip_limit(request: Request) -> None:
    """B6: the per-IP limit on the public ``/v1/auth/refresh`` (D-046). It runs before the
    integrity check and before any token lookup, so a flood from one address never reaches the
    database; requests under the limit are handled exactly as before. Generous and short-
    windowed because of carrier-grade NAT; the shared limiter keys it by a hash of the address
    and fails closed with ``503`` when Redis is unreachable."""
    services = auth_services(request)
    ip = client_ip(request, services.settings.trusted_proxy_hops)
    if ip is None:
        # Unknown address: never one shared bucket for everyone (F1). The refresh token's own
        # single use and reuse detection still apply.
        return
    await services.rate_limiter.hit(
        REFRESH_IP_BUCKET,
        ip,
        limit=services.settings.auth_refresh_limit_per_ip,
        window_seconds=services.settings.auth_refresh_window_seconds,
    )


# The ``dependencies`` of the refresh route (decorator dependencies run first).
REFRESH_IP_LIMIT = Depends(enforce_refresh_ip_limit)


async def authenticated_principal(request: Request) -> str:
    """``PrincipalResolver`` for ``strading.ops.idempotency.idempotency`` (replaces the P2
    test stand-in). User principals are ``USR-…``; staff get their own prefix in P10."""
    return (await authenticate_request(request)).user_public_id


def require_capability(name: Capability) -> Callable[..., Awaitable[AuthContext]]:
    async def dependency(request: Request, auth: CurrentAuth) -> AuthContext:
        if auth.status != "ACTIVE":
            raise AppError(ErrorCode.ACCOUNT_RESTRICTED)
        state = await auth_service(request).capabilities(auth)
        if not state.policy_configured:
            logger.error("consent_policy_missing", extra={"capability": name})
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        if not state.capabilities[name]:
            if state.terms_required:
                raise AppError(ErrorCode.TERMS_NOT_ACCEPTED)
            raise AppError(ErrorCode.ACCOUNT_RESTRICTED)
        return auth

    return dependency


async def require_step_up(request: Request, auth: CurrentAuth) -> AuthContext:
    services = auth_services(request)
    if auth.step_up_at is None or services.clock() - auth.step_up_at > services.step_up_max_age:
        raise AppError(ErrorCode.STEP_UP_REQUIRED)
    return auth


async def _integrity(
    request: Request,
    token: Annotated[
        str | None,
        Header(
            alias=INTEGRITY_HEADER,
            description="Play Integrity token (a development stub outside staging/prod).",
        ),
    ] = None,
) -> IntegrityVerdict:
    services = auth_services(request)
    verdict = await services.integrity.verify(token, binding=await _binding(request))
    require_integrity(verdict, endpoint=request.url.path)
    return verdict


async def _session_integrity(
    request: Request,
    token: Annotated[
        str | None,
        Header(
            alias=INTEGRITY_HEADER,
            description="Play Integrity token (a development stub outside staging/prod).",
        ),
    ] = None,
) -> IntegrityVerdict:
    """The integrity check for session actions (refresh, step-up). As for sign-in, a failed
    verdict is refused before anything else; first, a *failed* (not missing) verdict revokes
    the session it was presented for (B5, owner D-076 item 6), found from the refresh token in
    the body or the bearer token."""
    services = auth_services(request)
    verdict = await services.integrity.verify(token, binding=await _binding(request))
    if not verdict.passed:
        refresh_token: str | None = None
        with suppress(ValueError, TypeError, UnicodeDecodeError):
            body = await request.json()
            if isinstance(body, dict) and isinstance(body.get("refresh_token"), str):
                refresh_token = body["refresh_token"][:512]
        bearer = request.headers.get("authorization", "")
        access_token = bearer[7:] if bearer.lower().startswith("bearer ") else None
        await auth_service(request).revoke_on_integrity_failure(
            verdict, refresh_token=refresh_token, access_token=access_token
        )
        require_integrity(verdict, endpoint=request.url.path)
    return verdict


IntegrityCheck = Annotated[IntegrityVerdict, Depends(_integrity)]
SessionIntegrity = Annotated[IntegrityVerdict, Depends(_session_integrity)]
StepUpAuth = Annotated[AuthContext, Depends(require_step_up)]
