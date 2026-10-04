"""Product reviews (PDF §74; owner decisions D-078; engineering specifics D-079).

* ``GET /v1/products/{id}/reviews``: the visible reviews of an approved product.
* ``POST /v1/products/{id}/reviews``: review a completed purchase of the product (the buyer
  only; never the creator or the seller; one per order and per product; final once posted).
  Needs the ``can_buy`` capability and an ``Idempotency-Key``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.schemas import error_responses
from strading.auth.context import AuthContext
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    auth_services,
    authenticated_principal,
    require_capability,
)
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.reviews.service import ReviewService
from strading.reviews.views import ReviewListOut, ReviewPostedOut

router = APIRouter(prefix="/v1", tags=["reviews"])
ProductId = Annotated[str, Path(max_length=32)]


class ReviewIn(StrictModel):
    order_id: str = Field(max_length=32)
    rating: int = Field(strict=True, ge=1, le=5)
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


def review_service(request: Request) -> ReviewService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return ReviewService(db, auth_services(request))


Reviews = Annotated[ReviewService, Depends(review_service)]
Reviewer = Annotated[AuthContext, Depends(require_capability("can_buy"))]
ReviewGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("reviews.create", authenticated_principal, scope_to_path=True)),
]


@router.get(
    "/products/{product_id}/reviews",
    response_model=SuccessEnvelope[ReviewListOut],
    responses=error_responses(401, 404, 422, 503),
    dependencies=[READ_LIMIT],
)
async def list_reviews(
    product_id: ProductId,
    _auth: CurrentAuth,
    service: Reviews,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[ReviewListOut]:
    return success(await service.list_reviews(product_id, cursor=cursor, limit=limit))


@router.post(
    "/products/{product_id}/reviews",
    status_code=201,
    response_model=SuccessEnvelope[ReviewPostedOut],
    responses=error_responses(401, 403, 404, 409, 422, 429, 503),
)
async def post_review(
    product_id: ProductId, body: ReviewIn, auth: Reviewer, service: Reviews, guard: ReviewGuard
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.post(
                session,
                auth,
                product_id,
                order_public_id=body.order_id,
                rating=body.rating,
                body=body.text or None,
            ),
        )

    return await guard.run(operation)
