"""``/v1/me`` and ``/v1/consents`` (PDF §0A, §3, §24; D-031).

``/v1/me`` shows the caller's own account: public ID, username, the last four phone digits
(never the full number), status, capabilities and the terms still to accept.
``/v1/consents`` records acceptance of the current version of a published document.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from strading.api.routes.auth import account_out, client_ip
from strading.api.routes.schemas import AccountOut, ConsentIn, error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth, auth_service
from strading.auth.service import AuthService
from strading.core.envelope import SuccessEnvelope, success

router = APIRouter(prefix="/v1", tags=["account"])

Service = Annotated[AuthService, Depends(auth_service)]


@router.get(
    "/me",
    response_model=SuccessEnvelope[AccountOut],
    responses=error_responses(401, 503),
    dependencies=[READ_LIMIT],
)
async def me(auth: CurrentAuth, service: Service) -> SuccessEnvelope[AccountOut]:
    return success(account_out(await service.me(auth)))


@router.post(
    "/consents",
    response_model=SuccessEnvelope[AccountOut],
    responses=error_responses(401, 503),
)
async def accept_consent(
    body: ConsentIn, request: Request, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[AccountOut]:
    """Accept the current version of a published document. Repeating it is harmless."""
    summary = await service.accept_consent(
        auth, document_type=body.document_type, version=body.version, ip=client_ip(request)
    )
    return success(account_out(summary))
