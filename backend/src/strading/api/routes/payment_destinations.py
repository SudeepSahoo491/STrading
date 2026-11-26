"""Sellers' saved payment destinations and their use on listings (PDF §0A, §13, §48, §88;
owner decision D-062 items 2 and 3).

* No approval system: a seller saves bank, UPI or QR details and reuses them on listings.
* Saving, removing or re-activating a destination changes payout details. Owner D-130 removed
  the SMS step-up (cost): it still needs the signed-in seller's own session, the ``can_sell``
  capability on an active account, Play Integrity, server-side ownership checks and an
  ``Idempotency-Key``; every change is audited (masked values only) and announced to the owner
  as a Message Box security alert.
* Owner D-155: these endpoints answer only the destination's own seller, who sees the full
  account number and UPI ID and may give each destination a name ("PhonePe QR").
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.order_schemas import (
    DestinationCreateIn,
    DestinationLabelIn,
    FileIn,
    ListingDestinationsIn,
)
from strading.api.routes.schemas import error_responses
from strading.auth.context import AuthContext
from strading.auth.dependencies import (
    READ_LIMIT,
    IntegrityCheck,
    auth_services,
    authenticated_principal,
    require_capability,
)
from strading.core.envelope import SuccessEnvelope, success
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.payments.destinations import (
    DestinationInput,
    DestinationListOut,
    DestinationOut,
    DestinationService,
    ListingDestinationsOut,
)
from strading.products.views import UploadOut

router = APIRouter(prefix="/v1", tags=["payment destinations"])

_WRITE_ERRORS = error_responses(401, 403, 404, 409, 422, 429, 503)
_READ_ERRORS = error_responses(401, 403, 503)


def destination_service(request: Request) -> DestinationService:
    return DestinationService(
        auth_services(request),
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
        getattr(request.app.state, "payment_vault", None),
    )


Service = Annotated[DestinationService, Depends(destination_service)]
Seller = Annotated[AuthContext, Depends(require_capability("can_sell"))]


CreateGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("destinations.create", authenticated_principal, scope_to_path=False)),
]
QrGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("destinations.qr_upload", authenticated_principal, scope_to_path=False)),
]
RemoveGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("destinations.remove", authenticated_principal, scope_to_path=True)),
]
ReactivateGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("destinations.reactivate", authenticated_principal, scope_to_path=True)),
]
RenameGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("destinations.rename", authenticated_principal, scope_to_path=True)),
]
ListingGuard = Annotated[
    IdempotencyGuard,
    Depends(
        idempotency("listings.payment_destinations", authenticated_principal, scope_to_path=True)
    ),
]


@router.get(
    "/payment-destinations",
    response_model=SuccessEnvelope[DestinationListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_destinations(auth: Seller, service: Service, request: Request) -> Any:
    async with request.app.state.db.transaction() as session:
        return success(await service.list_destinations(session, auth))


@router.post(
    "/payment-destinations/qr-uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses=_WRITE_ERRORS,
)
async def qr_upload(
    body: FileIn, auth: Seller, service: Service, guard: QrGuard, _: IntegrityCheck
) -> Any:
    """A signed PUT for a UPI QR image; it is scanned before the destination can be used."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        upload_id, url, headers, expires_at = await service.issue_qr_upload(
            session,
            auth,
            content_type=body.content_type,
            file_name=body.file_name,
            size_bytes=body.size_bytes,
        )
        return IdempotentOutcome(
            201,
            UploadOut(
                upload_id=upload_id,
                method="PUT",
                signed_put_url=url,
                required_headers=headers,
                expires_at=expires_at,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/payment-destinations",
    status_code=201,
    response_model=SuccessEnvelope[DestinationOut],
    responses=_WRITE_ERRORS,
)
async def create_destination(
    body: DestinationCreateIn,
    auth: Seller,
    service: Service,
    guard: CreateGuard,
    _: IntegrityCheck,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.create(
                session,
                auth,
                DestinationInput(
                    type=body.type,
                    beneficiary_name=body.beneficiary_name,
                    account_number=body.account_number,
                    ifsc=body.ifsc,
                    upi_vpa=body.upi_vpa,
                    qr_upload_id=body.qr_upload_id,
                    label=body.label,
                ),
            ),
        )

    return await guard.run(operation)


@router.delete(
    "/payment-destinations/{destination_id}",
    response_model=SuccessEnvelope[DestinationOut],
    responses=_WRITE_ERRORS,
)
async def remove_destination(
    destination_id: str,
    auth: Seller,
    service: Service,
    guard: RemoveGuard,
    _: IntegrityCheck,
) -> Any:
    """Running orders keep their frozen instruction (§13)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(200, await service.remove(session, auth, destination_id))

    return await guard.run(operation)


@router.patch(
    "/payment-destinations/{destination_id}",
    response_model=SuccessEnvelope[DestinationOut],
    responses=_WRITE_ERRORS,
)
async def rename_destination(
    destination_id: str,
    body: DestinationLabelIn,
    auth: Seller,
    service: Service,
    guard: RenameGuard,
    _: IntegrityCheck,
) -> Any:
    """Set or remove the seller's own name for a destination (D-155); nothing else changes."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200, await service.rename(session, auth, destination_id, body.label)
        )

    return await guard.run(operation)


@router.post(
    "/payment-destinations/{destination_id}/reactivate",
    response_model=SuccessEnvelope[DestinationOut],
    responses=_WRITE_ERRORS,
)
async def reactivate_destination(
    destination_id: str,
    auth: Seller,
    service: Service,
    guard: ReactivateGuard,
    _: IntegrityCheck,
) -> Any:
    """Re-activate a paused destination; its not-working count restarts (D-062 item 3)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(200, await service.reactivate(session, auth, destination_id))

    return await guard.run(operation)


@router.put(
    "/listings/{listing_id}/payment-destinations",
    response_model=SuccessEnvelope[ListingDestinationsOut],
    responses=_WRITE_ERRORS,
)
async def set_listing_destinations(
    listing_id: str,
    body: ListingDestinationsIn,
    auth: Seller,
    service: Service,
    guard: ListingGuard,
) -> Any:
    """The saved destinations this listing offers, in order of preference."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200,
            await service.set_listing_destinations(session, auth, listing_id, body.destination_ids),
        )

    return await guard.run(operation)
