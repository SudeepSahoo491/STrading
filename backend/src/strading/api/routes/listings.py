"""Listings, the listing limit and discovery (PDF §7, §8, §12, §13, §25–§28, §59, §76;
D-049, D-051, D-052).

* Selling endpoints need a bearer token **and** the ``can_sell`` capability (D-031); until the
  consent policy is published they answer ``503`` (Q-040). Mutations need an
  ``Idempotency-Key`` (D-041); keys on ``/listings/{id}/...`` are scoped to the path.
* ``GET /v1/listings`` is the listing discovery endpoint (D-049 item 3): available listings
  only, server-side price band and price sort, an optional search by product title (owner
  D-124, superseding D-049's "no free-text search") and no seller identity.
* ``GET /v1/listings/{id}``: the seller's own view for the seller; the public detail for
  everyone else, and ``404`` for anyone else while the listing is not available.
* Buying (the buyer hold), sale completion, control results and staff decisions are
  service-layer interfaces for P6, P8 and P10; no P5 endpoint exposes them (D-049 item 5).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.listing_schemas import ListingCreateIn, ListingLimitIn, ListingUpdateIn
from strading.api.routes.schemas import error_responses
from strading.auth.context import AuthContext
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    auth_services,
    authenticated_principal,
    require_capability,
)
from strading.core.envelope import SuccessEnvelope, success
from strading.listings.service import ListingService
from strading.listings.views import (
    DiscoveryOut,
    ListingLimitOut,
    ListingListOut,
    ListingOut,
    PublicListingOut,
)
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency

router = APIRouter(prefix="/v1", tags=["listings"])

_WRITE_ERRORS = error_responses(401, 403, 404, 409, 422, 429, 503)
_READ_ERRORS = error_responses(401, 404, 422, 503)


def listing_service(request: Request) -> ListingService:
    return ListingService(
        request.app.state.db,
        auth_services(request),
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
    )


Service = Annotated[ListingService, Depends(listing_service)]
Seller = Annotated[AuthContext, Depends(require_capability("can_sell"))]

CreateGuard = Annotated[
    IdempotencyGuard, Depends(idempotency("listings.create", authenticated_principal))
]
UpdateGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("listings.update", authenticated_principal, scope_to_path=True)),
]
PublishGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("listings.publish", authenticated_principal, scope_to_path=True)),
]
CancelGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("listings.cancel", authenticated_principal, scope_to_path=True)),
]


# ---- discovery ------------------------------------------------------------------------
@router.get(
    "/listings",
    response_model=SuccessEnvelope[DiscoveryOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def discover_listings(
    auth: CurrentAuth,
    service: Service,
    price_band: Annotated[
        str | None, Query(max_length=24, pattern=r"^[0-9]{1,7}_[0-9]{1,7}$")
    ] = None,
    sort: Literal["newest", "price_asc", "price_desc"] = "newest",
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    q: Annotated[str | None, Query(min_length=2, max_length=60)] = None,
) -> SuccessEnvelope[DiscoveryOut]:
    """Available listings, filtered by a PDF price band and, when ``q`` is given, by product
    title (owner D-124), and sorted on the server."""
    return success(
        await service.discover(
            auth, price_band=price_band, sort=sort, cursor=cursor, limit=limit, query=q
        )
    )


@router.get(
    "/listings/my",
    response_model=SuccessEnvelope[ListingListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def my_listings(
    auth: CurrentAuth,
    service: Service,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[ListingListOut]:
    return success(await service.my_listings(auth, cursor=cursor, limit=limit))


# ---- selling --------------------------------------------------------------------------
@router.post(
    "/listings/resale-preview",
    response_model=SuccessEnvelope[ListingLimitOut],
    responses=_WRITE_ERRORS,
)
async def listing_limit(
    body: ListingLimitIn, auth: Seller, service: Service
) -> SuccessEnvelope[ListingLimitOut]:
    """ "You can currently list this product up to ₹X", computed on the server (§13 step 7).
    It changes nothing, so it needs no Idempotency-Key."""
    return success(
        await service.listing_limit(
            auth,
            listing_type=body.listing_type,
            product_public_id=body.product_id,
            license_public_id=body.source_license_id,
            price_paise=body.price_paise,
        )
    )


@router.post(
    "/listings",
    status_code=201,
    response_model=SuccessEnvelope[ListingOut],
    responses=_WRITE_ERRORS,
)
async def create_listing(
    body: ListingCreateIn, auth: Seller, service: Service, guard: CreateGuard
) -> Any:
    """Create a DRAFT listing after the rights gate and the server-side price limits."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.create_listing(
                session,
                auth,
                listing_type=body.listing_type,
                product_public_id=body.product_id,
                license_public_id=body.source_license_id,
                licence_type_code=body.licence_type_code,
                price_paise=body.price_paise,
                display_title=body.display_title,
                display_description=body.display_description,
            ),
        )

    return await guard.run(operation)


@router.get(
    "/listings/{listing_id}",
    response_model=SuccessEnvelope[ListingOut | PublicListingOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_listing(
    listing_id: str, auth: CurrentAuth, service: Service
) -> SuccessEnvelope[ListingOut | PublicListingOut]:
    return success(await service.get_listing(auth, listing_id))


@router.patch(
    "/listings/{listing_id}",
    response_model=SuccessEnvelope[ListingOut],
    responses=_WRITE_ERRORS,
)
async def update_listing(
    listing_id: str, body: ListingUpdateIn, auth: Seller, service: Service, guard: UpdateGuard
) -> Any:
    """Display metadata (and the price while still a draft); never the content."""
    changes = body.model_dump(include=body.model_fields_set)

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200, await service.update_listing(session, auth, listing_id, changes=changes)
        )

    return await guard.run(operation)


@router.post(
    "/listings/{listing_id}/publish",
    response_model=SuccessEnvelope[ListingOut],
    responses=_WRITE_ERRORS,
)
async def publish_listing(
    listing_id: str, auth: Seller, service: Service, guard: PublishGuard
) -> Any:
    """Re-check the gate, reserve the capacity and record the controls. The listing waits in
    PENDING_CONTROLS while any P8 control is pending; it is never published before then."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(200, await service.publish(session, auth, listing_id))

    return await guard.run(operation)


@router.post(
    "/listings/{listing_id}/cancel",
    response_model=SuccessEnvelope[ListingOut],
    responses=_WRITE_ERRORS,
)
async def cancel_listing(
    listing_id: str, auth: Seller, service: Service, guard: CancelGuard
) -> Any:
    """Withdraw the listing and release its capacity. Refused while a buyer holds it."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(200, await service.cancel(session, auth, listing_id))

    return await guard.run(operation)
