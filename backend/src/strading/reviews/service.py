"""Product reviews (PDF §74; owner decisions D-078; engineering specifics D-079).

* ``POST /v1/products/{id}/reviews``: only the buyer of a ``COMPLETED`` order of this product
  may review it, once per order and once per product (no repeated reviews), never the product's
  creator or the order's seller (no self-review), and not after the purchase was refunded
  (a resolved refund case). A posted review is final: users cannot edit it.
* Anti-manipulation: at most ``REVIEWS_PER_DAY`` reviews per user; a review between two
  accounts that trade with each other in both directions records a LOW review-farming signal
  for staff. A signal never hides a review by itself (§40).
* ``GET /v1/products/{id}/reviews``: the visible reviews of an approved product, newest first,
  with masked reviewer names and the rating summary. Hidden reviews stay stored and audited.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import and_, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.auth.services import AuthServices
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.engine import Database
from strading.db.models.identity import User
from strading.db.models.orders import Order
from strading.db.models.products import LIVE_PRODUCT_STATUSES, Product
from strading.db.models.refunds import RefundCase
from strading.db.models.reviews import ProductReview
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.fraud import signals
from strading.reviews.views import ReviewListOut, ReviewOut, ReviewPostedOut, ReviewSummaryOut
from strading.support.uploads import public_id

REVIEWS_PER_DAY: Final = 10
_DAY: Final = 86_400
_SORT: Final = "reviews"


def mask_username(username: str) -> str:
    """``sudeep`` → ``su***p`` (the P7 Level-B masking style)."""
    if len(username) <= 3:
        return username[0] + "***"
    return f"{username[:2]}***{username[-1]}"


class ReviewService:
    def __init__(self, db: Database, auth_services: AuthServices) -> None:
        self._db = db
        self._auth = auth_services

    async def post(
        self,
        session: AsyncSession,
        auth: AuthContext,
        product_public_id: str,
        *,
        order_public_id: str,
        rating: int,
        body: str | None,
    ) -> ReviewPostedOut:
        product = (
            await session.execute(
                select(Product.id, Product.public_id, Product.creator_user_id).where(
                    Product.public_id == public_id(product_public_id, "PRD")
                )
            )
        ).one_or_none()
        if product is None:
            raise AppError(ErrorCode.NOT_FOUND)
        order = (
            await session.execute(
                select(Order).where(
                    Order.public_id == public_id(order_public_id, "ORD"),
                    Order.buyer_user_id == auth.user_id,
                    Order.product_id == product.id,
                )
            )
        ).scalar_one_or_none()
        if order is None:
            raise AppError(ErrorCode.NOT_FOUND)
        if order.status != "COMPLETED":
            raise AppError(ErrorCode.CONFLICT_STATE, "Only a completed purchase can be reviewed.")
        if auth.user_id in {product.creator_user_id, order.seller_user_id}:
            raise AppError(ErrorCode.CONFLICT_STATE, "You cannot review your own product.")
        refunded = (
            await session.execute(
                select(RefundCase.id).where(
                    RefundCase.order_id == order.id, RefundCase.status == "RESOLVED"
                )
            )
        ).first()
        if refunded is not None:
            raise AppError(ErrorCode.CONFLICT_STATE, "A refunded purchase cannot be reviewed.")
        await self._auth.rate_limiter.hit(
            "reviews.user", auth.user_public_id, limit=REVIEWS_PER_DAY, window_seconds=_DAY
        )
        review_id = uuid7()
        try:
            async with session.begin_nested():
                review_public = await insert_with_public_id(
                    session,
                    "REV",
                    lambda pid: pg_insert(ProductReview).values(
                        id=review_id,
                        public_id=pid,
                        product_id=product.id,
                        order_id=order.id,
                        listing_id=order.listing_id,
                        reviewer_user_id=auth.user_id,
                        seller_user_id=order.seller_user_id,
                        rating=rating,
                        body=body,
                    ),
                    constraint="uq_product_reviews_public_id",
                )
        except IntegrityError as exc:
            if violated_constraint(exc) in {
                "uq_product_reviews_order_id",
                "uq_product_reviews_product_id_reviewer_user_id",
            }:
                raise AppError(
                    ErrorCode.CONFLICT_STATE, "You have already reviewed this product."
                ) from None
            raise
        reciprocal = (
            await session.execute(
                select(Order.id).where(
                    Order.status == "COMPLETED",
                    Order.buyer_user_id == order.seller_user_id,
                    Order.seller_user_id == auth.user_id,
                )
            )
        ).first()
        if reciprocal is not None:
            await signals.record(
                session,
                code="REVIEW_RECIPROCAL_TRADE",
                severity="LOW",
                user_id=auth.user_id,
                related_user_id=order.seller_user_id,
                product_id=product.id,
                dedupe_key=f"REVIEW_RECIPROCAL_TRADE:{review_public}",
                detail={"review_id": review_public},
            )
        await record_audit(
            session,
            actor=Actor("USER", auth.user_public_id),
            action="review.posted",
            resource_type="product_review",
            resource_id=review_public,
            after={"product": product.public_id, "order": order.public_id, "rating": rating},
        )
        return ReviewPostedOut(review_id=review_public, status="VISIBLE")

    async def list_reviews(
        self, product_public_id: str, *, cursor: str | None, limit: int
    ) -> ReviewListOut:
        async with self._db.transaction() as session:
            product_id = (
                await session.execute(
                    select(Product.id).where(
                        Product.public_id == public_id(product_public_id, "PRD"),
                        Product.status.in_(LIVE_PRODUCT_STATUSES),
                    )
                )
            ).scalar_one_or_none()
            if product_id is None:
                raise AppError(ErrorCode.NOT_FOUND)
            visible = and_(
                ProductReview.product_id == product_id, ProductReview.status == "VISIBLE"
            )
            statement = (
                select(
                    ProductReview.id,
                    ProductReview.public_id,
                    ProductReview.rating,
                    ProductReview.body,
                    ProductReview.created_at,
                    User.username,
                )
                .join(User, User.id == ProductReview.reviewer_user_id)
                .where(visible)
                .order_by(ProductReview.created_at.desc(), ProductReview.id.desc())
                .limit(limit + 1)
            )
            if cursor is not None:
                at, row_id = cursor_datetime(cursor, _SORT)
                try:
                    marker = uuid.UUID(row_id)
                except ValueError:
                    raise invalid_cursor() from None
                statement = statement.where(
                    tuple_(ProductReview.created_at, ProductReview.id) < tuple_(at, marker)
                )
            rows = (await session.execute(statement)).all()
            count, total = (
                await session.execute(
                    select(func.count(), func.coalesce(func.sum(ProductReview.rating), 0)).where(
                        visible
                    )
                )
            ).one()
        page = rows[:limit]
        # Average in tenths, rounded down (integers only; no floats, D-007).
        average_tenths = (int(total) * 10) // int(count) if count else None
        return ReviewListOut(
            items=[
                ReviewOut(
                    review_id=row.public_id,
                    rating=row.rating,
                    text=row.body,
                    reviewer=mask_username(row.username),
                    created_at=row.created_at,
                )
                for row in page
            ],
            summary=ReviewSummaryOut(
                count=int(count),
                average_rating=None
                if average_tenths is None
                else f"{average_tenths // 10}.{average_tenths % 10}",
            ),
            next_cursor=encode_cursor(_SORT, page[-1].created_at, page[-1].id)
            if len(rows) > limit
            else None,
        )
