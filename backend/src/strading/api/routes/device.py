"""``/v1/device``: hardware-backed device key enrolment (owner decision D-139, Q-064 option C).

Both endpoints are public (they run before any session exists) and carry no Play Integrity
token (the device has nothing to prove yet); they are rate limited per IP address and per
installation. The server never trusts the device: the certificate chain is verified here
against Google's pinned attestation roots and its status list (``strading.auth.
key_attestation``). Responses are never cached.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import auth_services
from strading.auth.device_keys import DeviceKeyService
from strading.core.client_ip import client_ip as resolve_client_ip
from strading.core.envelope import StrictModel, SuccessEnvelope, success

router = APIRouter(prefix="/v1/device", tags=["device"])
_ERRORS = error_responses(403, 409, 422, 429, 503)


def device_key_service(request: Request) -> DeviceKeyService:
    return DeviceKeyService(request.app.state.db, auth_services(request))


Service = Annotated[DeviceKeyService, Depends(device_key_service)]


def _ip(request: Request) -> str | None:
    return resolve_client_ip(request, request.app.state.settings.trusted_proxy_hops)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


class DeviceChallengeIn(StrictModel):
    installation_id: uuid.UUID


class DeviceChallengeOut(StrictModel):
    challenge: str = Field(description="32 random bytes, base64. Single use.")
    expires_in_seconds: int


class DeviceRegisterIn(StrictModel):
    installation_id: uuid.UUID
    challenge: str = Field(min_length=40, max_length=64)
    chain: list[str] = Field(
        min_length=2,
        max_length=10,
        description="The Android Keystore attestation certificate chain, DER as base64, "
        "leaf first.",
    )


class DeviceRegisterOut(StrictModel):
    key_id: str
    expires_at: datetime
    security_level: int = Field(description="1 = TEE, 2 = StrongBox (never software).")


@router.post("/challenge", response_model=SuccessEnvelope[DeviceChallengeOut], responses=_ERRORS)
async def challenge(
    body: DeviceChallengeIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[DeviceChallengeOut]:
    """A fresh attestation challenge for one installation (D-139). The app passes it to
    ``KeyGenParameterSpec.setAttestationChallenge`` and registers the resulting chain."""
    value, ttl = await service.challenge(body.installation_id, ip=_ip(request))
    _no_store(response)
    return success(DeviceChallengeOut(challenge=value, expires_in_seconds=ttl))


@router.post(
    "/register",
    status_code=201,
    response_model=SuccessEnvelope[DeviceRegisterOut],
    responses=_ERRORS,
)
async def register(
    body: DeviceRegisterIn, request: Request, response: Response, service: Service
) -> SuccessEnvelope[DeviceRegisterOut]:
    """Register the installation's attested key. The chain must prove TEE or StrongBox, a locked
    bootloader with verified boot, this package signed with the release certificate and a
    recent patch level, and must end at a Google attestation root with nothing revoked. The
    installation's previous key is revoked. `403 INTEGRITY_CHECK_FAILED` otherwise."""
    registered = await service.register(
        body.installation_id, challenge=body.challenge, chain=body.chain, ip=_ip(request)
    )
    _no_store(response)
    return success(
        DeviceRegisterOut(
            key_id=registered.key_id,
            expires_at=registered.expires_at,
            security_level=registered.security_level,
        )
    )
