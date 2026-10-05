"""Products, listings, moderation, product reports, reviews and the fraud views (PDF §11, §13,
§33, §34, §40–§43, §59, §74; owner D-049 item 5, D-076 items 5 and 9, D-078; D-080 item 1).

The P5–P9 staff use cases, unchanged. Fraud signals and listing risk reviews are read-only
inputs to human decisions: nothing here punishes anyone automatically from a single heuristic,
and no new heuristic is added (§40, SECURITY_MODEL §12).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    ReasonIn,
    UserFilter,
    money,
    optional_user_id,
    page,
    public_id,
)
from strading.admin_api.deps import Db, require
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.behaviour import FraudSignal
from strading.db.models.conduct import ContentReport, RiskReviewCase
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.products import ModerationCase, Product
from strading.db.models.reviews import ProductReview
from strading.fraud.listing_checks import decide_listing_review
from strading.listings.staff import Decision, decide_product_moderation
from strading.reports import staff as reports
from strading.reviews import staff as reviews

router = APIRouter(prefix="/v1/admin", tags=["admin-moderation"])

ReadProducts = Annotated[StaffPrincipal, Depends(require("products.read"))]
ReadListings = Annotated[StaffPrincipal, Depends(require("listings.read"))]
Moderate = Annotated[StaffPrincipal, Depends(require("moderation.manage"))]
Reports = Annotated[StaffPrincipal, Depends(require("reports.manage"))]
Reviews = Annotated[StaffPrincipal, Depends(require("reviews.manage"))]
ReadFraud = Annotated[StaffPrincipal, Depends(require("fraud.read"))]
ManageFraud = Annotated[StaffPrincipal, Depends(require("fraud.manage"))]
Status = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")]


class ProductItem(StrictModel):
    product_id: str
    title: str
    creator_id: str
    product_type: str
    status: str
    moderation_status: str
    created_at: datetime


class ProductList(StrictModel):
    items: list[ProductItem]
    next_cursor: str | None


class ModerationCaseOut(StrictModel):
    case_id: str
    subject_type: str
    status: str
    reason: str
    decision: str | None
    decided_at: datetime | None
    created_at: datetime


class ProductDetail(ProductItem):
    description: str | None
    licence_type_code: str | None
    original_price: MoneyOut | None
    moderation_cases: list[ModerationCaseOut]


class ModerationIn(StrictModel):
    decision: Decision
    reason: Reason


class ListingItem(StrictModel):
    listing_id: str
    product_id: str
    seller_id: str
    listing_type: str
    status: str
    price: MoneyOut
    created_at: datetime
    published_at: datetime | None


class ListingList(StrictModel):
    items: list[ListingItem]
    next_cursor: str | None


class ReportItem(StrictModel):
    report_id: str
    product_id: str
    category: str
    reason: str | None
    status: str
    case_id: str | None
    created_at: datetime


class ReportList(StrictModel):
    items: list[ReportItem]
    next_cursor: str | None


class ReportActionIn(StrictModel):
    action: Literal["ESCALATE", "CLOSE"]
    status: Literal["UNDER_REVIEW", "ACTION_REQUIRED"] | None = None
    blocking: bool = False
    outcome: Literal["RESOLVED", "REJECTED"] | None = None
    reason: Reason


class CaseOut(StrictModel):
    case_id: str
    subject_type: str
    reason_code: str
    risk_class: str | None
    blocking: bool
    status: str
    decision: str | None
    decided_at: datetime | None
    created_at: datetime
    detail: dict[str, Any] | None


class CaseList(StrictModel):
    items: list[CaseOut]
    next_cursor: str | None


class ReviewItem(StrictModel):
    review_id: str
    product_id: str
    reviewer_id: str
    rating: int
    body: str | None
    status: str
    moderation_reason_code: str | None
    created_at: datetime


class ReviewList(StrictModel):
    items: list[ReviewItem]
    next_cursor: str | None


class HideIn(StrictModel):
    reason_code: reviews.HideReason
    reason: Reason


class SignalItem(StrictModel):
    signal_code: str
    severity: str
    blocking: bool
    score: int | None
    user_id: str | None
    order_id: str | None
    created_at: datetime


class SignalList(StrictModel):
    items: list[SignalItem]
    next_cursor: str | None


class RiskDecisionIn(StrictModel):
    approve: bool
    reason: Reason


class DoneOut(StrictModel):
    id: str
    status: str


async def _public(session: AsyncSession, model: Any, row_id: object) -> str | None:
    if row_id is None:
        return None
    value: object = (
        await session.execute(select(model.public_id).where(model.id == row_id))
    ).scalar_one()
    return str(value)


async def _product_item(session: AsyncSession, product: Product) -> ProductItem:
    return ProductItem(
        product_id=product.public_id,
        title=product.title,
        creator_id=str(await _public(session, User, product.creator_user_id)),
        product_type=product.product_type,
        status=product.status,
        moderation_status=product.moderation_status,
        created_at=product.created_at,
    )


# ---- products and moderation ------------------------------------------------------------------
@router.get("/products", response_model=SuccessEnvelope[ProductList], responses=ERRORS)
async def list_products(
    principal: ReadProducts,
    db: Db,
    moderation_status: Status = None,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ProductList]:
    """The product list; ``moderation_status=PENDING`` is the moderation queue."""
    statement = select(Product)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(Product.creator_user_id == uid)
        if moderation_status is not None:
            statement = statement.where(Product.moderation_status == moderation_status)
        rows, next_cursor = await page(
            session,
            statement,
            created=Product.created_at,
            key=Product.public_id,
            sort="admin_products",
            cursor=cursor,
            limit=limit,
        )
        items = [await _product_item(session, row.Product) for row in rows]
    return success(ProductList(items=items, next_cursor=next_cursor))


@router.get(
    "/products/{product_id}", response_model=SuccessEnvelope[ProductDetail], responses=ERRORS
)
async def get_product(
    product_id: PublicId, principal: ReadProducts, db: Db
) -> SuccessEnvelope[ProductDetail]:
    async with db.transaction() as session:
        product = (
            await session.execute(
                select(Product).where(Product.public_id == public_id(product_id, "PRD"))
            )
        ).scalar_one_or_none()
        if product is None:
            raise AppError(ErrorCode.NOT_FOUND)
        cases = (
            await session.execute(
                select(ModerationCase)
                .where(ModerationCase.product_id == product.id)
                .order_by(ModerationCase.created_at)
            )
        ).scalars()
        detail = ProductDetail(
            **(await _product_item(session, product)).model_dump(),
            description=product.description,
            licence_type_code=product.licence_type_code,
            original_price=money(product.original_price_paise),
            moderation_cases=[
                ModerationCaseOut(
                    case_id=c.public_id,
                    subject_type=c.subject_type,
                    status=c.status,
                    reason=c.reason,
                    decision=c.decision,
                    decided_at=c.decided_at,
                    created_at=c.created_at,
                )
                for c in cases
            ],
        )
    return success(detail)


@router.post(
    "/moderation/{product_id}/decision", response_model=SuccessEnvelope[DoneOut], responses=ERRORS
)
async def moderation_decision(
    product_id: PublicId, body: ModerationIn, principal: Moderate, db: Db
) -> SuccessEnvelope[DoneOut]:
    """Approve or reject a product's moderation (§13, §34; D-049 item 5)."""
    async with db.transaction() as session:
        status = await decide_product_moderation(
            session,
            principal,
            product_public_id=public_id(product_id, "PRD"),
            decision=body.decision,
            reason=body.reason,
        )
    return success(DoneOut(id=product_id.upper(), status=status))


@router.get("/listings", response_model=SuccessEnvelope[ListingList], responses=ERRORS)
async def list_listings(
    principal: ReadListings,
    db: Db,
    status: Status = None,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ListingList]:
    statement = select(Listing, Product.public_id.label("product"), User.public_id.label("seller"))
    statement = statement.join(Product, Product.id == Listing.product_id).join(
        User, User.id == Listing.seller_user_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(Listing.seller_user_id == uid)
        if status is not None:
            statement = statement.where(Listing.status == status)
        rows, next_cursor = await page(
            session,
            statement,
            created=Listing.created_at,
            key=Listing.public_id,
            sort="admin_listings",
            cursor=cursor,
            limit=limit,
        )
    return success(
        ListingList(
            items=[
                ListingItem(
                    listing_id=row.Listing.public_id,
                    product_id=row.product,
                    seller_id=row.seller,
                    listing_type=row.Listing.listing_type,
                    status=row.Listing.status,
                    price=money(row.Listing.price_paise),
                    created_at=row.Listing.created_at,
                    published_at=row.Listing.published_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


# ---- reports (§11, §33) -----------------------------------------------------------------------
@router.get("/reports", response_model=SuccessEnvelope[ReportList], responses=ERRORS)
async def list_reports(
    principal: Reports,
    db: Db,
    status: Status = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ReportList]:
    statement = select(ContentReport, Product.public_id.label("product")).join(
        Product, Product.id == ContentReport.product_id
    )
    if status is not None:
        statement = statement.where(ContentReport.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=ContentReport.created_at,
            key=ContentReport.public_id,
            sort="admin_reports",
            cursor=cursor,
            limit=limit,
        )
        items = [
            ReportItem(
                report_id=row.ContentReport.public_id,
                product_id=row.product,
                category=row.ContentReport.category,
                reason=row.ContentReport.reason,
                status=row.ContentReport.status,
                case_id=await _public(session, RiskReviewCase, row.ContentReport.review_case_id),
                created_at=row.ContentReport.created_at,
            )
            for row in rows
        ]
    return success(ReportList(items=items, next_cursor=next_cursor))


@router.post("/reports/{case_id}/action", response_model=SuccessEnvelope[DoneOut], responses=ERRORS)
async def report_action(
    case_id: PublicId, body: ReportActionIn, principal: Reports, db: Db
) -> SuccessEnvelope[DoneOut]:
    """Escalate (optionally blocking: the product's listings are held) or close a product's
    report case. A report never punishes anyone by itself (§11)."""
    async with db.transaction() as session:
        if body.action == "ESCALATE":
            if body.status is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Choose the case status.")
            await reports.escalate(
                session,
                principal,
                case_public_id=case_id,
                status=body.status,
                blocking=body.blocking,
                reason=body.reason,
            )
            status: str = body.status
        else:
            if body.outcome is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Choose the outcome.")
            await reports.close(
                session, principal, case_public_id=case_id, outcome=body.outcome, reason=body.reason
            )
            status = body.outcome
    return success(DoneOut(id=case_id.upper(), status=status))


# ---- reviews (§74) ----------------------------------------------------------------------------
@router.get("/reviews", response_model=SuccessEnvelope[ReviewList], responses=ERRORS)
async def list_reviews(
    principal: Reviews,
    db: Db,
    status: Status = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ReviewList]:
    statement = select(
        ProductReview, Product.public_id.label("product"), User.public_id.label("reviewer")
    )
    statement = statement.join(Product, Product.id == ProductReview.product_id).join(
        User, User.id == ProductReview.reviewer_user_id
    )
    if status is not None:
        statement = statement.where(ProductReview.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=ProductReview.created_at,
            key=ProductReview.public_id,
            sort="admin_reviews",
            cursor=cursor,
            limit=limit,
        )
    return success(
        ReviewList(
            items=[
                ReviewItem(
                    review_id=row.ProductReview.public_id,
                    product_id=row.product,
                    reviewer_id=row.reviewer,
                    rating=row.ProductReview.rating,
                    body=row.ProductReview.body,
                    status=row.ProductReview.status,
                    moderation_reason_code=row.ProductReview.moderation_reason_code,
                    created_at=row.ProductReview.created_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.post("/reviews/{review_id}/hide", response_model=SuccessEnvelope[DoneOut], responses=ERRORS)
async def hide_review(
    review_id: PublicId, body: HideIn, principal: Reviews, db: Db
) -> SuccessEnvelope[DoneOut]:
    """Hide a review for a listed reason; never for being negative (§74)."""
    async with db.transaction() as session:
        await reviews.hide_review(
            session,
            principal,
            review_public_id=review_id,
            reason_code=body.reason_code,
            reason=body.reason,
        )
    return success(DoneOut(id=review_id.upper(), status="HIDDEN"))


@router.post(
    "/reviews/{review_id}/unhide", response_model=SuccessEnvelope[DoneOut], responses=ERRORS
)
async def unhide_review(
    review_id: PublicId, body: ReasonIn, principal: Reviews, db: Db
) -> SuccessEnvelope[DoneOut]:
    async with db.transaction() as session:
        await reviews.unhide_review(
            session, principal, review_public_id=review_id, reason=body.reason
        )
    return success(DoneOut(id=review_id.upper(), status="PUBLISHED"))


# ---- fraud (§40–§43) --------------------------------------------------------------------------
@router.get("/fraud", response_model=SuccessEnvelope[SignalList], responses=ERRORS)
async def list_fraud_signals(
    principal: ReadFraud,
    db: Db,
    user_id: UserFilter = None,
    severity: Annotated[str | None, Query(pattern=r"^[A-Z]{3,16}$")] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[SignalList]:
    """Fraud signals: inputs to review, never punishments by themselves."""
    statement = select(FraudSignal)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(FraudSignal.user_id == uid)
        if severity is not None:
            statement = statement.where(FraudSignal.severity == severity)
        rows, next_cursor = await page(
            session,
            statement,
            created=FraudSignal.created_at,
            key=FraudSignal.id,
            sort="admin_fraud",
            cursor=cursor,
            limit=limit,
        )
        from strading.db.models.orders import Order  # noqa: PLC0415 - avoids a wide import

        items = [
            SignalItem(
                signal_code=row.FraudSignal.signal_code,
                severity=row.FraudSignal.severity,
                blocking=row.FraudSignal.blocking,
                score=row.FraudSignal.score,
                user_id=await _public(session, User, row.FraudSignal.user_id),
                order_id=await _public(session, Order, row.FraudSignal.order_id),
                created_at=row.FraudSignal.created_at,
            )
            for row in rows
        ]
    return success(SignalList(items=items, next_cursor=next_cursor))


@router.get("/risk-reviews", response_model=SuccessEnvelope[CaseList], responses=ERRORS)
async def list_risk_reviews(
    principal: ReadFraud,
    db: Db,
    status: Status = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[CaseList]:
    """Listing risk reviews and product report cases (P8)."""
    statement = select(RiskReviewCase)
    if status is not None:
        statement = statement.where(RiskReviewCase.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=RiskReviewCase.created_at,
            key=RiskReviewCase.public_id,
            sort="admin_risk_reviews",
            cursor=cursor,
            limit=limit,
        )
    return success(
        CaseList(
            items=[
                CaseOut(
                    case_id=row.RiskReviewCase.public_id,
                    subject_type=row.RiskReviewCase.subject_type,
                    reason_code=row.RiskReviewCase.reason_code,
                    risk_class=row.RiskReviewCase.risk_class,
                    blocking=row.RiskReviewCase.blocking,
                    status=row.RiskReviewCase.status,
                    decision=row.RiskReviewCase.decision,
                    decided_at=row.RiskReviewCase.decided_at,
                    created_at=row.RiskReviewCase.created_at,
                    detail=row.RiskReviewCase.detail,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/risk-reviews/{case_id}/decision", response_model=SuccessEnvelope[DoneOut], responses=ERRORS
)
async def risk_review_decision(
    case_id: PublicId, body: RiskDecisionIn, principal: ManageFraud, db: Db
) -> SuccessEnvelope[DoneOut]:
    """Approve or reject a listing held for risk review (P8 listing checks)."""
    async with db.transaction() as session:
        status = await decide_listing_review(
            session, principal, case_public_id=case_id, approve=body.approve, reason=body.reason
        )
    return success(DoneOut(id=case_id.upper(), status=status))


_ = Field  # (kept for readers: request models use Field constraints)
