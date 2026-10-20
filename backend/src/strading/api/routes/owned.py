"""Owned Things (PDF §30, §45; owner decision D-071).

* ``GET /v1/owned-items`` and ``GET /v1/owned-items/{license_id}``: the caller's library.
* ``POST /v1/owned-items/{license_id}/open-session``: a short-lived content session bound to
  the caller's user and backend session, after the server re-checks licence, account and
  content status. No device binding, no offline keys.
* ``GET /v1/content-sessions/{session_id}/files/{index}``: the bytes, served by the API with
  byte ranges and ``Cache-Control: no-store``; never a storage URL.
* ``POST /v1/owned-items/{license_id}/sync-access``: the authoritative state and whether the
  app must purge its encrypted cache.
* ``POST /v1/owned-items/{license_id}/delivery-receipt`` (D-099): the app confirms that it
  received every file, verified it against the recorded SHA-256 and committed it to its
  encrypted store; afterwards the item opens offline on the device and is not delivered again.

An Owned Thing is addressed by its licence ID. There is no share or export endpoint, and the
one delivery per item goes only into the app's encrypted store.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import Response, StreamingResponse

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth, auth_services
from strading.core.envelope import SuccessEnvelope, success
from strading.owned.service import OwnedThingsService
from strading.owned.views import (
    ContentSessionOut,
    DeliveryReceiptIn,
    OwnedItemListOut,
    OwnedItemOut,
    SyncAccessOut,
)

router = APIRouter(prefix="/v1", tags=["owned-things"])
_READ_ERRORS = error_responses(401, 404, 422, 503)
_OPEN_ERRORS = error_responses(401, 403, 404, 422, 429, 503)


def owned_service(request: Request) -> OwnedThingsService:
    return OwnedThingsService(
        request.app.state.db,
        auth_services(request),
        request.app.state.settings,
        getattr(request.app.state, "content_store", None),
    )


Owned = Annotated[OwnedThingsService, Depends(owned_service)]
LicenceId = Annotated[str, Path(max_length=40)]


@router.get(
    "/owned-items",
    response_model=SuccessEnvelope[OwnedItemListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_owned_items(
    auth: CurrentAuth,
    service: Owned,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[OwnedItemListOut]:
    return success(await service.list_items(auth, cursor=cursor, limit=limit))


@router.get(
    "/owned-items/{license_id}",
    response_model=SuccessEnvelope[OwnedItemOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_owned_item(
    license_id: LicenceId, auth: CurrentAuth, service: Owned
) -> SuccessEnvelope[OwnedItemOut]:
    return success(await service.get_item(auth, license_id))


@router.post(
    "/owned-items/{license_id}/open-session",
    response_model=SuccessEnvelope[ContentSessionOut],
    responses=_OPEN_ERRORS,
)
async def open_session(
    license_id: LicenceId, auth: CurrentAuth, service: Owned
) -> SuccessEnvelope[ContentSessionOut]:
    """Authorize the one-time delivery of the item's files to the buyer's app (D-099)."""
    return success(await service.open_session(auth, license_id))


@router.post(
    "/owned-items/{license_id}/sync-access",
    response_model=SuccessEnvelope[SyncAccessOut],
    responses=_READ_ERRORS,
)
async def sync_access(
    license_id: LicenceId, auth: CurrentAuth, service: Owned
) -> SuccessEnvelope[SyncAccessOut]:
    return success(await service.sync(auth, license_id))


@router.post(
    "/owned-items/{license_id}/delivery-receipt",
    response_model=SuccessEnvelope[OwnedItemOut],
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def delivery_receipt(
    license_id: LicenceId, body: DeliveryReceiptIn, auth: CurrentAuth, service: Owned
) -> SuccessEnvelope[OwnedItemOut]:
    """Confirm the delivery after the app verified and stored every file (D-099). Repeating
    it changes nothing."""
    return success(await service.confirm_delivery(auth, license_id, body))


@router.get(
    "/content-sessions/{session_id}/files/{index}",
    response_class=StreamingResponse,
    responses={
        200: {"content": {"application/octet-stream": {}}, "description": "The content bytes."},
        206: {"description": "The requested byte range."},
        416: {"description": "The byte range cannot be satisfied."},
        **error_responses(401, 403, 404, 422, 503),
    },
)
async def content(
    session_id: Annotated[str, Path(max_length=40)],
    index: Annotated[int, Path(ge=1, le=1000)],
    auth: CurrentAuth,
    service: Owned,
    range_header: Annotated[str | None, Header(alias="Range", max_length=100)] = None,
) -> Response:
    """Serve one file of a live content session to its own user and backend session."""
    result = await service.content(auth, session_id, index, range_header)
    if result.body is None:
        return Response(status_code=result.status_code, headers=result.headers)
    return StreamingResponse(
        result.body,
        status_code=result.status_code,
        media_type=result.media_type,
        headers=result.headers,
    )
