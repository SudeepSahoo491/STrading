"""Products, listings, moderation, product reports, reviews and the fraud views (PDF §11, §13,
§33, §34, §40–§43, §59, §74; owner D-049 item 5, D-076 items 5 and 9, D-078; D-080 item 1).

The P5–P9 staff use cases, unchanged. Fraud signals and listing risk reviews are read-only
inputs to human decisions: nothing here punishes anyone automatically from a single heuristic,
and no new heuristic is added (§40, SECURITY_MODEL §12).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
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
from strading.audit.writer import record_audit
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.behaviour import FraudSignal
from strading.db.models.conduct import ContentReport, RiskReviewCase
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.orders import (
    ListingPaymentDestination,
    ManualPaymentInstruction,
    Order,
    PayoutDestination,
)
from strading.db.models.products import ModerationCase, Product
from strading.db.models.reviews import ProductReview
from strading.fraud import risk
from strading.fraud.conduct import decide_conduct_case
from strading.fraud.listing_checks import decide_listing_review
from strading.fraud.policies import RISK_KEY, FraudRiskPolicy
from strading.listings.staff import Decision, decide_product_moderation
from strading.orders.policies import required
from strading.payments.vault import PaymentDataVault
from strading.reports import staff as reports
from strading.reviews import staff as reviews
from strading.support import attachments
from strading.support.views import AttachmentOut

router = APIRouter(prefix="/v1/admin", tags=["admin-moderation"])

ReadProducts = Annotated[StaffPrincipal, Depends(require("products.read"))]
ReadListings = Annotated[StaffPrincipal, Depends(require("listings.read"))]
Moderate = Annotated[StaffPrincipal, Depends(require("moderation.manage"))]
Reports = Annotated[StaffPrincipal, Depends(require("reports.manage"))]
Reviews = Annotated[StaffPrincipal, Depends(require("reviews.manage"))]
ReadFraud = Annotated[StaffPrincipal, Depends(require("fraud.read"))]
ManageFraud = Annotated[StaffPrincipal, Depends(require("fraud.manage"))]
ManageFraudStepUp = Annotated[StaffPrincipal, Depends(require("fraud.manage", step_up=True))]
Status = Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")]
_DETAIL_ROWS = 50  # listings, orders and other reports shown on one report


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


class UserRef(StrictModel):
    user_id: str
    username: str
    status: str


class DestinationRef(StrictModel):
    """A seller's payment destination, masked as in the seller's own list (§88)."""

    destination_id: str
    type: str
    status: str
    beneficiary_name: str | None
    account_last4: str | None
    ifsc: str | None
    upi_vpa_masked: str | None
    # D-123 (owner): SUPER_ADMIN sees the full account number and UPI ID (audited).
    account_number: str | None = None
    upi_vpa: str | None = None


class ReportListing(StrictModel):
    listing_id: str
    listing_type: str
    status: str
    price: MoneyOut
    seller: UserRef
    published_at: datetime | None
    payment_destinations: list[DestinationRef]


class ReportOrder(StrictModel):
    order_id: str
    listing_id: str
    status: str
    amount: MoneyOut
    payment_route: str
    destination_id: str | None
    buyer: UserRef
    seller: UserRef
    created_at: datetime


class ReportProduct(StrictModel):
    product_id: str
    title: str
    product_type: str
    status: str
    moderation_status: str
    creator: UserRef


class OtherReport(StrictModel):
    report_id: str
    category: str
    reason: str | None
    status: str
    reporter: UserRef
    created_at: datetime


class ReportDetail(StrictModel):
    """Everything SUPER_ADMIN needs to decide a report by eye (D-121): the report and its files,
    the product, every listing with its price and payment destinations, the product's orders and
    the other reports on it."""

    report_id: str
    category: str
    reason: str | None
    status: str
    case_id: str
    case_status: str
    case_blocking: bool
    reported_listing_id: str | None
    created_at: datetime
    reporter: UserRef
    attachments: list[AttachmentOut]
    product: ReportProduct
    listings: list[ReportListing]
    orders: list[ReportOrder]
    other_reports: list[OtherReport]


class ReportActionIn(StrictModel):
    action: Literal["ESCALATE", "CLOSE"]
    status: Literal["UNDER_REVIEW", "ACTION_REQUIRED"] | None = None
    blocking: bool = False
    outcome: Literal["RESOLVED", "REJECTED"] | None = None
    block_product: bool = False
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
    # D-121: what the case is about and the evidence behind it, so SUPER_ADMIN can check it.
    subject_id: str | None = None  # the listing, user or product
    seller_id: str | None = None
    seller_username: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class RiskCaseDetail(StrictModel):
    """One risk case with what it is about (D-121): the held listing with its price and payment
    destinations, its product, and the orders behind the seller's signals."""

    case: CaseOut
    seller: UserRef | None
    listing: ReportListing | None
    product: ReportProduct | None
    orders: list[ReportOrder]
    reports: list[str]  # the product reports this case was opened for
    # For a product case: every listing of the product, with price and payment destinations.
    listings: list[ReportListing]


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


class ConductDecisionIn(StrictModel):
    """D-156: warn (Message Box), block, or give free (never flagged again for this pattern)."""

    decision: Literal["WARN", "BLOCK", "GIVE_FREE"]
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


@router.get("/reports/{report_id}", response_model=SuccessEnvelope[ReportDetail], responses=ERRORS)
async def get_report(
    report_id: PublicId, request: Request, principal: Reports, db: Db
) -> SuccessEnvelope[ReportDetail]:
    async with db.transaction() as session:
        report = (
            await session.execute(
                select(ContentReport).where(ContentReport.public_id == public_id(report_id, "RPT"))
            )
        ).scalar_one_or_none()
        if report is None:
            raise AppError(ErrorCode.NOT_FOUND)
        vault = getattr(request.app.state, "payment_vault", None)
        detail = await _report_detail(session, report, vault)
        if vault is not None:
            await record_audit(
                session,
                actor=principal.actor,
                action="payment_details.viewed",
                resource_type="content_report",
                resource_id=report.public_id,
            )
        return success(detail)


async def _user_refs(session: AsyncSession, ids: set[Any]) -> dict[Any, UserRef]:
    if not ids:
        return {}
    rows = await session.execute(
        select(User.id, User.public_id, User.username, User.status).where(User.id.in_(ids))
    )
    return {
        row.id: UserRef(user_id=row.public_id, username=row.username, status=row.status)
        for row in rows
    }


async def _report_detail(
    session: AsyncSession, report: ContentReport, vault: PaymentDataVault | None = None
) -> ReportDetail:
    product = (
        await session.execute(select(Product).where(Product.id == report.product_id))
    ).scalar_one()
    case = (
        await session.execute(
            select(RiskReviewCase).where(RiskReviewCase.id == report.review_case_id)
        )
    ).scalar_one()
    listings = (
        (
            await session.execute(
                select(Listing)
                .where(Listing.product_id == product.id)
                .order_by(Listing.created_at.desc())
                .limit(_DETAIL_ROWS)
            )
        )
        .scalars()
        .all()
    )
    destinations: dict[Any, list[DestinationRef]] = {listing.id: [] for listing in listings}
    if listings:
        rows = await session.execute(
            select(ListingPaymentDestination.listing_id, PayoutDestination)
            .join(
                PayoutDestination,
                PayoutDestination.id == ListingPaymentDestination.destination_id,
            )
            .where(ListingPaymentDestination.listing_id.in_(destinations))
            .order_by(ListingPaymentDestination.position)
        )
        for row in rows:
            destinations[row.listing_id].append(_destination(row.PayoutDestination, vault))
    orders = (
        await session.execute(
            select(
                Order,
                Listing.public_id.label("listing"),
                PayoutDestination.public_id.label("dest"),
            )
            .join(Listing, Listing.id == Order.listing_id)
            .outerjoin(ManualPaymentInstruction, ManualPaymentInstruction.order_id == Order.id)
            .outerjoin(
                PayoutDestination,
                PayoutDestination.id == ManualPaymentInstruction.destination_id,
            )
            .where(Order.product_id == product.id)
            .order_by(Order.created_at.desc())
            .limit(_DETAIL_ROWS)
        )
    ).all()
    others = (
        (
            await session.execute(
                select(ContentReport)
                .where(ContentReport.product_id == product.id, ContentReport.id != report.id)
                .order_by(ContentReport.created_at.desc())
                .limit(_DETAIL_ROWS)
            )
        )
        .scalars()
        .all()
    )
    people = await _user_refs(
        session,
        {report.reporter_user_id, product.creator_user_id}
        | {listing.seller_user_id for listing in listings}
        | {row.Order.buyer_user_id for row in orders}
        | {row.Order.seller_user_id for row in orders}
        | {other.reporter_user_id for other in others},
    )
    files = await attachments.views_for(session, report_id=report.id)
    reported = next((x.public_id for x in listings if x.id == report.listing_id), None)
    if report.listing_id is not None and reported is None:
        reported = await _public(session, Listing, report.listing_id)
    return ReportDetail(
        report_id=report.public_id,
        category=report.category,
        reason=report.reason,
        status=report.status,
        case_id=case.public_id,
        case_status=case.status,
        case_blocking=case.blocking,
        reported_listing_id=reported,
        created_at=report.created_at,
        reporter=people[report.reporter_user_id],
        attachments=files.get(report.id, []),
        product=ReportProduct(
            product_id=product.public_id,
            title=product.title,
            product_type=product.product_type,
            status=product.status,
            moderation_status=product.moderation_status,
            creator=people[product.creator_user_id],
        ),
        listings=[
            ReportListing(
                listing_id=listing.public_id,
                listing_type=listing.listing_type,
                status=listing.status,
                price=money(listing.price_paise),
                seller=people[listing.seller_user_id],
                published_at=listing.published_at,
                payment_destinations=destinations[listing.id],
            )
            for listing in listings
        ],
        orders=[
            ReportOrder(
                order_id=row.Order.public_id,
                listing_id=row.listing,
                status=row.Order.status,
                amount=money(row.Order.amount_paise),
                payment_route=row.Order.payment_route,
                destination_id=row.dest,
                buyer=people[row.Order.buyer_user_id],
                seller=people[row.Order.seller_user_id],
                created_at=row.Order.created_at,
            )
            for row in orders
        ],
        other_reports=[
            OtherReport(
                report_id=other.public_id,
                category=other.category,
                reason=other.reason,
                status=other.status,
                reporter=people[other.reporter_user_id],
                created_at=other.created_at,
            )
            for other in others
        ],
    )


def _destination(row: PayoutDestination, vault: PaymentDataVault | None = None) -> DestinationRef:
    account = vpa = None
    if vault is not None and row.account_number_encrypted is not None:
        account = vault.reveal_or_none(
            "account_number", row.account_number_encrypted, row.data_key_version
        )
    if vault is not None and row.upi_vpa_encrypted is not None:
        vpa = vault.reveal_or_none("upi_vpa", row.upi_vpa_encrypted, row.data_key_version)
    return DestinationRef(
        account_number=account,
        upi_vpa=vpa,
        destination_id=row.public_id,
        type=row.type,
        status=row.status,
        beneficiary_name=row.beneficiary_name,
        account_last4=row.account_last4,
        ifsc=row.ifsc,
        upi_vpa_masked=row.upi_vpa_masked,
    )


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
                session,
                principal,
                case_public_id=case_id,
                outcome=body.outcome,
                reason=body.reason,
                block_product=body.block_product,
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
    """Fraud signals: inputs to review, never punishments by themselves. Owner D-158: LOW
    signals (for example a phone moving between Wi-Fi and mobile data) are left out unless the
    ``severity`` filter asks for them."""
    statement = select(FraudSignal)
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(FraudSignal.user_id == uid)
        if severity is not None:
            statement = statement.where(FraudSignal.severity == severity)
        else:
            statement = statement.where(FraudSignal.severity != "LOW")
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
        items = [await _risk_case(session, row.RiskReviewCase) for row in rows]
    return success(CaseList(items=items, next_cursor=next_cursor))


async def _risk_case(session: AsyncSession, case: RiskReviewCase) -> CaseOut:
    """One risk case with its subject and, for a listing or a user, the signals behind the
    seller's risk, read now (each with the order or listing it came from; D-121)."""
    subject_id = seller_id = seller_username = None
    seller_uuid = None
    if case.subject_type == "LISTING":
        row = (
            await session.execute(
                select(Listing.public_id, User.id, User.public_id, User.username)
                .join(User, User.id == Listing.seller_user_id)
                .where(Listing.id == case.subject_id)
            )
        ).one_or_none()
        if row is not None:
            subject_id, seller_uuid, seller_id, seller_username = row
    elif case.subject_type == "USER":
        user = (
            await session.execute(
                select(User.id, User.public_id, User.username).where(User.id == case.subject_id)
            )
        ).one_or_none()
        if user is not None:
            seller_uuid, seller_id, seller_username = user
            subject_id = seller_id
    elif case.subject_type == "PRODUCT":
        subject_id = await _public(session, Product, case.subject_id)
    evidence: list[dict[str, Any]] = []
    if seller_uuid is not None:
        policy = (await required(session, RISK_KEY, FraudRiskPolicy)).value
        since = case.created_at - timedelta(days=policy.signal_lookback_days)
        evidence = await risk.signal_evidence(session, seller_uuid, since=since)
    return CaseOut(
        case_id=case.public_id,
        subject_type=case.subject_type,
        reason_code=case.reason_code,
        risk_class=case.risk_class,
        blocking=case.blocking,
        status=case.status,
        decision=case.decision,
        decided_at=case.decided_at,
        created_at=case.created_at,
        detail=case.detail,
        subject_id=subject_id,
        seller_id=seller_id,
        seller_username=seller_username,
        evidence=evidence,
    )


@router.get(
    "/risk-reviews/{case_id}", response_model=SuccessEnvelope[RiskCaseDetail], responses=ERRORS
)
async def get_risk_review(
    case_id: PublicId, request: Request, principal: ReadFraud, db: Db
) -> SuccessEnvelope[RiskCaseDetail]:
    vault = getattr(request.app.state, "payment_vault", None)
    async with db.transaction() as session:
        case = (
            await session.execute(
                select(RiskReviewCase).where(RiskReviewCase.public_id == public_id(case_id, "CASE"))
            )
        ).scalar_one_or_none()
        if case is None:
            raise AppError(ErrorCode.NOT_FOUND)
        out = await _risk_case(session, case)
        listing = product = None
        if case.subject_type == "LISTING":
            listing = (
                await session.execute(select(Listing).where(Listing.id == case.subject_id))
            ).scalar_one_or_none()
        product_id = listing.product_id if listing is not None else None
        if case.subject_type == "PRODUCT":
            product_id = case.subject_id
        if product_id is not None:
            product = (
                await session.execute(select(Product).where(Product.id == product_id))
            ).scalar_one_or_none()
        cited = {item["order_id"] for item in out.evidence if item.get("order_id")}
        orders = []
        if cited:
            orders = list(
                (
                    await session.execute(
                        select(
                            Order,
                            Listing.public_id.label("listing"),
                            PayoutDestination.public_id.label("dest"),
                        )
                        .join(Listing, Listing.id == Order.listing_id)
                        .outerjoin(
                            ManualPaymentInstruction,
                            ManualPaymentInstruction.order_id == Order.id,
                        )
                        .outerjoin(
                            PayoutDestination,
                            PayoutDestination.id == ManualPaymentInstruction.destination_id,
                        )
                        .where(Order.public_id.in_(cited))
                        .order_by(Order.created_at.desc())
                    )
                ).all()
            )
        seller_uuid = None
        if listing is not None:
            seller_uuid = listing.seller_user_id
        elif case.subject_type == "USER":
            seller_uuid = case.subject_id
        people = await _user_refs(
            session,
            {x for x in (seller_uuid,) if x is not None}
            | ({product.creator_user_id} if product is not None else set())
            | {row.Order.buyer_user_id for row in orders}
            | {row.Order.seller_user_id for row in orders},
        )
        destinations: list[DestinationRef] = []
        if listing is not None:
            destinations = [
                _destination(row, vault)
                for row in (
                    await session.execute(
                        select(PayoutDestination)
                        .join(
                            ListingPaymentDestination,
                            ListingPaymentDestination.destination_id == PayoutDestination.id,
                        )
                        .where(ListingPaymentDestination.listing_id == listing.id)
                        .order_by(ListingPaymentDestination.position)
                    )
                ).scalars()
            ]
        reports = list(
            (
                await session.execute(
                    select(ContentReport.public_id)
                    .where(ContentReport.review_case_id == case.id)
                    .order_by(ContentReport.created_at)
                )
            ).scalars()
        )
        listings: list[ReportListing] = []
        order_rows = [_report_order(row, people) for row in orders]
        if case.subject_type == "PRODUCT" and reports:
            first = (
                await session.execute(
                    select(ContentReport).where(ContentReport.public_id == reports[0])
                )
            ).scalar_one()
            shown = await _report_detail(session, first, vault)
            listings = shown.listings
            order_rows = shown.orders
        if vault is not None and (destinations or listings):
            await record_audit(
                session,
                actor=principal.actor,
                action="payment_details.viewed",
                resource_type="risk_review_case",
                resource_id=case.public_id,
            )
        return success(
            RiskCaseDetail(
                case=out,
                reports=reports,
                listings=listings,
                seller=people.get(seller_uuid),
                listing=None
                if listing is None
                else ReportListing(
                    listing_id=listing.public_id,
                    listing_type=listing.listing_type,
                    status=listing.status,
                    price=money(listing.price_paise),
                    seller=people[listing.seller_user_id],
                    published_at=listing.published_at,
                    payment_destinations=destinations,
                ),
                product=None
                if product is None
                else ReportProduct(
                    product_id=product.public_id,
                    title=product.title,
                    product_type=product.product_type,
                    status=product.status,
                    moderation_status=product.moderation_status,
                    creator=people[product.creator_user_id],
                ),
                orders=order_rows,
            )
        )


def _report_order(row: Any, people: dict[Any, UserRef]) -> ReportOrder:
    return ReportOrder(
        order_id=row.Order.public_id,
        listing_id=row.listing,
        status=row.Order.status,
        amount=money(row.Order.amount_paise),
        payment_route=row.Order.payment_route,
        destination_id=row.dest,
        buyer=people[row.Order.buyer_user_id],
        seller=people[row.Order.seller_user_id],
        created_at=row.Order.created_at,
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


@router.post(
    "/risk-reviews/{case_id}/conduct-decision",
    response_model=SuccessEnvelope[DoneOut],
    responses=ERRORS,
)
async def conduct_review_decision(
    case_id: PublicId, body: ConductDecisionIn, principal: ManageFraudStepUp, db: Db
) -> SuccessEnvelope[DoneOut]:
    """Decide a seller conduct case (D-156: many own cancellations in a row, or the hourly
    listing limit): warn, block, or give free. Returns the account status afterwards."""
    async with db.transaction() as session:
        status = await decide_conduct_case(
            session,
            principal,
            case_public_id=case_id,
            decision=body.decision,
            reason=body.reason,
        )
    return success(DoneOut(id=case_id.upper(), status=status))


_ = Field  # (kept for readers: request models use Field constraints)
