"""Licences and licence certificates (PDF §6, §30; owner decision D-072).

* ``GET /v1/licenses`` and ``GET /v1/licenses/{license_id}``: the caller's licences only.
* ``GET /v1/licenses/{license_id}/certificate``: a short-lived, single-purpose access grant
  bound to the caller's user and backend session.
* ``GET /v1/certificate-grants/{grant_id}/document``: the server-generated PDF, rendered on
  request, ``Cache-Control: no-store``. There is no permanent or public certificate URL.

Licence transfers happen only inside order finalization (§77); no endpoint transfers one.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import Response

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth, auth_services
from strading.core.envelope import SuccessEnvelope, success
from strading.licences.service import LicenceService
from strading.licences.views import CertificateGrantOut, LicenceListOut, LicenceOut

router = APIRouter(prefix="/v1", tags=["licences"])
_READ_ERRORS = error_responses(401, 404, 422, 503)


def licence_service(request: Request) -> LicenceService:
    return LicenceService(request.app.state.db, auth_services(request), request.app.state.settings)


Licences = Annotated[LicenceService, Depends(licence_service)]
LicenceId = Annotated[str, Path(max_length=40)]


@router.get(
    "/licenses",
    response_model=SuccessEnvelope[LicenceListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_licences(
    auth: CurrentAuth,
    service: Licences,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[LicenceListOut]:
    return success(await service.list_licences(auth, cursor=cursor, limit=limit))


@router.get(
    "/licenses/{license_id}",
    response_model=SuccessEnvelope[LicenceOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_licence(
    license_id: LicenceId, auth: CurrentAuth, service: Licences
) -> SuccessEnvelope[LicenceOut]:
    return success(await service.get_licence(auth, license_id))


@router.get(
    "/licenses/{license_id}/certificate",
    response_model=SuccessEnvelope[CertificateGrantOut],
    responses=error_responses(401, 404, 422, 429, 503),
)
async def certificate(
    license_id: LicenceId, auth: CurrentAuth, service: Licences
) -> SuccessEnvelope[CertificateGrantOut]:
    """A short-lived authorization to view the certificate (D-072)."""
    return success(await service.certificate_grant(auth, license_id))


@router.get(
    "/certificate-grants/{grant_id}/document",
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The licence certificate."},
        **error_responses(401, 403, 404, 422, 503),
    },
    dependencies=[READ_LIMIT],
)
async def certificate_document(
    grant_id: Annotated[str, Path(max_length=40)], auth: CurrentAuth, service: Licences
) -> Response:
    document = await service.certificate_document(auth, grant_id)
    return Response(
        content=document,
        media_type="application/pdf",
        headers={
            "Cache-Control": "no-store, private",
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
    )
