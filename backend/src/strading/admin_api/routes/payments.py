"""Orders, payments, payment evidence and the SUPER_ADMIN payment-review queue (PDF §15–§18,
§56, §59; owner D-055 to D-068, D-078 item 3, D-080 items 1, 4, 6 and 7; SECURITY_MODEL §4).

These endpoints expose the P6–P9 service layer unchanged:

* **Evidence is not proof.** Staff see each party's typed details, the OCR readings and the
  screenshot-integrity signals, and the screenshot itself through a 5-minute signed URL (an
  audited view); none of it completes anything by itself.
* **Decisions** (step-up, ``Idempotency-Key``): verify (finalizes through the one idempotent
  transaction, §56; never without the seller's evidence, D-059; never below the order amount,
  D-058 item e, D-080 item 7), reject, request more evidence, open a review on a party's
  request, cancel, and the staff re-run of transaction verification. Over- and underpayment
  keep their P9 handling (D-080 items 6 and 7). SUPER_ADMIN decides; there is no second
  approval (D-080 item 2).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    ReasonIn,
    UserFilter,
    guard,
    money,
    optional_user_id,
    page,
    public_id,
)
from strading.admin_api.deps import Db, require, staff_services
from strading.audit.writer import Actor, record_audit
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.db.models.evidence import (
    EvidenceFile,
    EvidenceIntegrityResult,
    EvidenceOcrResult,
    EvidenceRetentionEvent,
    Payment,
    PaymentEvidenceSubmission,
    PaymentReviewCase,
    TransactionVerificationRecord,
)
from strading.db.models.identity import User
from strading.db.models.listings import Listing
from strading.db.models.orders import (
    ManualPaymentInstruction,
    Order,
    OrderStatusHistory,
    PayoutDestination,
)
from strading.db.models.products import Product, ProductFile
from strading.db.models.rewards import Settlement
from strading.domain.money import money_json
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.orders.policies import SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy, required
from strading.payments import review
from strading.payments.vault import PaymentDataVault
from strading.payments.verification import TransactionVerificationService
from strading.penalties import false_utr
from strading.storage.services import StorageServices

router = APIRouter(prefix="/v1/admin", tags=["admin-payments"])

ReadOrders = Annotated[StaffPrincipal, Depends(require("orders.read"))]
ReadPayments = Annotated[StaffPrincipal, Depends(require("payments.read", step_up=True))]
Decide = Annotated[StaffPrincipal, Depends(require("payments.decide", step_up=True))]
Penalties = Annotated[StaffPrincipal, Depends(require("penalties.manage", step_up=True))]
DecisionGuard = Annotated[IdempotencyGuard, Depends(guard("payment_review.decision"))]
CancelGuard = Annotated[IdempotencyGuard, Depends(guard("orders.cancel"))]
RunGuard = Annotated[IdempotencyGuard, Depends(guard("orders.verification_run"))]
EVIDENCE_URL_TTL = timedelta(minutes=5)

Buyer = aliased(User)
Seller = aliased(User)


# D-122 item 3: a locked order that did not succeed is marked and listed first.
NOT_SUCCESSFUL: Final = ("EXPIRED", "REJECTED", "CANCELLED", "FROZEN", "UNDER_REVIEW")


class OrderItem(StrictModel):
    order_id: str
    status: str
    amount: MoneyOut
    buyer_id: str
    seller_id: str
    listing_type: str
    created_at: datetime
    completed_at: datetime | None
    needs_attention: bool


class OrderListingOut(StrictModel):
    """The listing item the buyer saw (D-122 item 4)."""

    listing_id: str
    product_id: str
    title: str
    product_type: str
    listing_type: str
    licence_type_code: str
    price: MoneyOut
    # D-123: the product's preview image, a short-lived signed URL.
    preview_url: str | None = None


class OrderList(StrictModel):
    items: list[OrderItem]
    next_cursor: str | None


class HistoryOut(StrictModel):
    from_status: str | None
    to_status: str
    actor_type: str
    reason: str
    created_at: datetime


class SettlementOut(StrictModel):
    settlement_id: str
    status: str
    gross: MoneyOut
    platform_fee: MoneyOut
    net: MoneyOut


class PaymentOut(StrictModel):
    payment_id: str
    order_id: str
    amount: MoneyOut
    amount_received: MoneyOut | None
    verified_by: str
    verified_at: datetime


class EvidenceOut(StrictModel):
    evidence_id: str
    order_id: str
    role: str
    version_no: int
    status: str
    payment_route: str
    amount_claimed: MoneyOut | None
    utr_reference: str | None
    created_at: datetime
    file_status: str | None
    file_deleted: bool  # the screenshot left storage after the order ended (D-118)
    ocr: dict[str, Any] | None
    integrity: dict[str, Any] | None


class VerificationOut(StrictModel):
    result: str
    adapter: str
    review_reasons: list[str]
    checks: dict[str, Any] | list[Any]
    created_at: datetime


class ReviewCaseItem(StrictModel):
    case_id: str
    order_id: str
    status: str
    priority: int
    reasons: list[str]
    requested_party: str | None
    detected_paid_amount: MoneyOut | None
    payment_shortfall: MoneyOut | None
    opened_at: datetime
    closed_at: datetime | None


class ReviewCaseList(StrictModel):
    items: list[ReviewCaseItem]
    next_cursor: str | None


class InstructionOut(StrictModel):
    """The payment instruction frozen for the order, masked (§88; D-121): what the buyer was told
    to pay, to compare with both screenshots."""

    route: str
    destination_id: str
    amount: MoneyOut
    beneficiary_name: str | None
    account_last4: str | None
    ifsc: str | None
    upi_vpa_masked: str | None
    # D-123 (owner): SUPER_ADMIN sees the full bank account number and UPI ID (audited).
    account_number: str | None = None
    upi_vpa: str | None = None
    expires_at: datetime


class OrderDetail(OrderItem):
    product_id: str
    listing_id: str
    item: OrderListingOut
    payment_instruction: InstructionOut | None
    frozen_from_status: str | None
    buyer_evidence_status: str
    seller_evidence_status: str
    # The seller's clock (D-056) and the late window it gives (D-119), for judging lateness.
    seller_evidence_clock_started_at: datetime | None
    seller_late_window_opens_at: datetime | None
    seller_late_window_closes_at: datetime | None
    reward_snapshot: dict[str, Any]
    purchase_reward: MoneyOut | None
    lock_expires_at: datetime | None
    history: list[HistoryOut]
    settlement: SettlementOut | None
    payment: PaymentOut | None
    evidence: list[EvidenceOut]
    review_cases: list[ReviewCaseItem]
    verifications: list[VerificationOut]


class ReviewCaseDetail(StrictModel):
    case: ReviewCaseItem
    order: OrderDetail


class PaymentList(StrictModel):
    items: list[PaymentOut]
    next_cursor: str | None


class EvidenceList(StrictModel):
    items: list[EvidenceOut]
    next_cursor: str | None


class EvidenceFileOut(StrictModel):
    url: str
    expires_at: datetime


class DecisionIn(StrictModel):
    decision: Literal["VERIFY", "REJECT"]
    amount_received_paise: Annotated[int | None, Field(ge=1, le=10**12)] = None
    reason: Reason


class DecisionOut(StrictModel):
    case_id: str
    order_id: str
    decision: str
    order_status: str


class EvidenceRequestIn(StrictModel):
    party: Literal["BUYER", "SELLER"]
    note: Reason


class CancelIn(StrictModel):
    reason_code: review.StaffCancelReason
    reason: Reason


class OrderActionOut(StrictModel):
    order_id: str
    order_status: str
    outcome: str | None = None


class FalseUtrOut(StrictModel):
    order_id: str
    incident_id: str
    incident_no: int
    penalty_case_opened: bool


def _order_item(order: Order, buyer: str, seller: str) -> OrderItem:
    return OrderItem(
        order_id=order.public_id,
        status=order.status,
        amount=money(order.amount_paise),
        buyer_id=buyer,
        seller_id=seller,
        listing_type=order.listing_type,
        created_at=order.created_at,
        completed_at=order.completed_at,
        needs_attention=order.status in NOT_SUCCESSFUL,
    )


def _case_item(case: PaymentReviewCase, order_public_id: str) -> ReviewCaseItem:
    return ReviewCaseItem(
        case_id=case.public_id,
        order_id=order_public_id,
        status=case.status,
        priority=case.priority,
        reasons=list(case.reasons or []),
        requested_party=case.requested_party,
        detected_paid_amount=money(case.detected_paid_amount_paise),
        payment_shortfall=money(case.payment_shortfall_paise),
        opened_at=case.opened_at,
        closed_at=case.closed_at,
    )


def _ocr(row: EvidenceOcrResult | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "status": row.status,
        "engine": row.engine,
        "utr": row.utr_value,
        # The money shape, as every other amount, so the apps show "₹111", never raw paise.
        "amount": None if row.amount_paise is None else money_json(row.amount_paise),
        "provider": row.provider,
        "transaction_date": None if row.txn_date is None else row.txn_date.isoformat(),
        "transaction_time": None if row.txn_time is None else row.txn_time.isoformat(),
        "payer_name": row.payer_name,
        "payee_name": row.payee_name,
        "payee_vpa": row.payee_vpa,
        "transaction_status": row.transaction_status,
        "mean_confidence": None if row.mean_confidence is None else float(row.mean_confidence),
    }


def _integrity(row: EvidenceIntegrityResult | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"status": row.status, "risk_score": row.risk_score, "signals": list(row.signals)}


async def _evidence(
    session: AsyncSession, statement: Any, *, cursor: str | None = None, limit: int = 100
) -> tuple[list[EvidenceOut], str | None]:
    rows, next_cursor = await page(
        session,
        statement,
        created=PaymentEvidenceSubmission.created_at,
        key=PaymentEvidenceSubmission.public_id,
        sort="admin_evidence",
        cursor=cursor,
        limit=limit,
    )
    items: list[EvidenceOut] = []
    for row in rows:
        submission: PaymentEvidenceSubmission = row.PaymentEvidenceSubmission
        file = (
            await session.execute(
                select(EvidenceFile).where(EvidenceFile.upload_id == submission.upload_id)
            )
        ).scalar_one_or_none()
        ocr = integrity = None
        deleted = False
        if file is not None:
            deleted = (
                await session.execute(
                    select(EvidenceRetentionEvent.id).where(
                        EvidenceRetentionEvent.evidence_file_id == file.id,
                        EvidenceRetentionEvent.event_type == "DELETED",
                    )
                )
            ).first() is not None
            ocr = (
                await session.execute(
                    select(EvidenceOcrResult)
                    .where(EvidenceOcrResult.evidence_file_id == file.id)
                    .order_by(EvidenceOcrResult.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            integrity = (
                await session.execute(
                    select(EvidenceIntegrityResult)
                    .where(EvidenceIntegrityResult.evidence_file_id == file.id)
                    .order_by(EvidenceIntegrityResult.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        items.append(
            EvidenceOut(
                evidence_id=submission.public_id,
                order_id=row.order_public_id,
                role=submission.role,
                version_no=submission.version_no,
                status=submission.status,
                payment_route=submission.payment_route,
                amount_claimed=money(submission.amount_claimed_paise),
                utr_reference=submission.utr_reference,
                created_at=submission.created_at,
                file_status=None if file is None else file.status,
                file_deleted=deleted,
                ocr=_ocr(ocr),
                integrity=_integrity(integrity),
            )
        )
    return items, next_cursor


def _evidence_query() -> Any:
    return select(PaymentEvidenceSubmission, Order.public_id.label("order_public_id")).join(
        Order, Order.id == PaymentEvidenceSubmission.order_id
    )


async def _order(session: AsyncSession, order_public_id: str) -> tuple[Order, str, str]:
    row = (
        await session.execute(
            select(Order, Buyer.public_id, Seller.public_id)
            .join(Buyer, Buyer.id == Order.buyer_user_id)
            .join(Seller, Seller.id == Order.seller_user_id)
            .where(Order.public_id == public_id(order_public_id, "ORD"))
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return row[0], row[1], row[2]


@dataclass(frozen=True, slots=True)
class StaffView:
    """What a staff read of an order may open (D-123): the payment data keys for the full
    instruction and storage for the product preview. Each full reveal is audited."""

    vault: PaymentDataVault | None
    storage: StorageServices | None
    actor: Actor


def staff_view(request: Request, principal: StaffPrincipal) -> StaffView:
    return StaffView(
        vault=getattr(request.app.state, "payment_vault", None),
        storage=getattr(request.app.state, "storage_services", None),
        actor=principal.actor,
    )


async def _order_detail(
    session: AsyncSession, order_public_id: str, view: StaffView | None = None
) -> OrderDetail:
    order, buyer, seller = await _order(session, order_public_id)
    history = (
        await session.execute(
            select(OrderStatusHistory)
            .where(OrderStatusHistory.order_id == order.id)
            .order_by(OrderStatusHistory.created_at)
        )
    ).scalars()
    settlement = (
        await session.execute(select(Settlement).where(Settlement.order_id == order.id))
    ).scalar_one_or_none()
    payment = (
        await session.execute(select(Payment).where(Payment.order_id == order.id))
    ).scalar_one_or_none()
    cases = (
        await session.execute(
            select(PaymentReviewCase)
            .where(PaymentReviewCase.order_id == order.id)
            .order_by(PaymentReviewCase.opened_at)
        )
    ).scalars()
    verifications = (
        await session.execute(
            select(TransactionVerificationRecord)
            .where(TransactionVerificationRecord.order_id == order.id)
            .order_by(TransactionVerificationRecord.created_at)
        )
    ).scalars()
    evidence, _ = await _evidence(
        session, _evidence_query().where(PaymentEvidenceSubmission.order_id == order.id)
    )
    product = (
        await session.execute(select(Product).where(Product.id == order.product_id))
    ).scalar_one()
    listing = (
        await session.execute(select(Listing).where(Listing.id == order.listing_id))
    ).scalar_one()
    product_public, listing_public = product.public_id, listing.public_id
    preview_url = None
    if view is not None and view.storage is not None:
        preview = (
            await session.execute(
                select(ProductFile.bucket, ProductFile.object_key).where(
                    ProductFile.product_version_id == order.product_version_id,
                    ProductFile.role == "PREVIEW",
                    ProductFile.status == "CLEAN",
                )
            )
        ).first()
        if preview is not None:
            preview_url = view.storage.signer.signed_get(
                bucket=preview.bucket, key=preview.object_key, ttl=view.storage.preview_ttl
            )
    instruction = (
        await session.execute(
            select(ManualPaymentInstruction, PayoutDestination.public_id)
            .join(
                PayoutDestination, PayoutDestination.id == ManualPaymentInstruction.destination_id
            )
            .where(ManualPaymentInstruction.order_id == order.id)
        )
    ).one_or_none()
    account_number = upi_vpa = None
    if view is not None and view.vault is not None and instruction is not None:
        frozen = instruction[0]
        if frozen.account_number_encrypted is not None:
            account_number = view.vault.reveal_or_none(
                "account_number", frozen.account_number_encrypted, frozen.data_key_version
            )
        if frozen.upi_vpa_encrypted is not None:
            upi_vpa = view.vault.reveal_or_none(
                "upi_vpa", frozen.upi_vpa_encrypted, frozen.data_key_version
            )
        if account_number is not None or upi_vpa is not None:
            await record_audit(
                session,
                actor=view.actor,
                action="payment_details.viewed",
                resource_type="order",
                resource_id=order.public_id,
            )
    clock = order.seller_evidence_clock_started_at
    window = None
    if clock is not None:
        timeouts = await required(session, SELLER_TIMEOUTS_KEY, SellerTimeoutPolicy)
        window = timeouts.value.late_window(clock)
    return OrderDetail(
        **_order_item(order, buyer, seller).model_dump(),
        product_id=product_public,
        listing_id=listing_public,
        item=OrderListingOut(
            listing_id=listing_public,
            product_id=product_public,
            title=product.title,
            product_type=product.product_type,
            listing_type=order.listing_type,
            licence_type_code=order.licence_type_code,
            price=money(listing.price_paise),
            preview_url=preview_url,
        ),
        payment_instruction=None
        if instruction is None
        else InstructionOut(
            route=instruction[0].route,
            destination_id=instruction[1],
            amount=money(instruction[0].amount_paise),
            beneficiary_name=instruction[0].beneficiary_name,
            account_last4=instruction[0].account_last4,
            ifsc=instruction[0].ifsc,
            upi_vpa_masked=instruction[0].upi_vpa_masked,
            account_number=account_number,
            upi_vpa=upi_vpa,
            expires_at=instruction[0].expires_at,
        ),
        frozen_from_status=order.frozen_from_status,
        buyer_evidence_status=order.buyer_evidence_status,
        seller_evidence_status=order.seller_evidence_status,
        seller_evidence_clock_started_at=clock,
        seller_late_window_opens_at=None if window is None else window[0],
        seller_late_window_closes_at=None if window is None else window[1],
        reward_snapshot=dict(order.reward_config_snapshot or {}),
        purchase_reward=money(order.purchase_reward_paise),
        lock_expires_at=order.lock_expires_at,
        history=[
            HistoryOut(
                from_status=h.from_status,
                to_status=h.to_status,
                actor_type=h.actor_type,
                reason=h.reason,
                created_at=h.created_at,
            )
            for h in history
        ],
        settlement=None
        if settlement is None
        else SettlementOut(
            settlement_id=settlement.public_id,
            status=settlement.status,
            gross=money(settlement.gross_entitlement_paise),
            platform_fee=money(settlement.platform_fee_paise),
            net=money(settlement.net_entitlement_paise),
        ),
        payment=None if payment is None else _payment(payment, order.public_id),
        evidence=evidence,
        review_cases=[_case_item(case, order.public_id) for case in cases],
        verifications=[
            VerificationOut(
                result=v.result,
                adapter=v.adapter,
                review_reasons=list(v.review_reasons or []),
                checks=v.checks,
                created_at=v.created_at,
            )
            for v in verifications
        ],
    )


def _payment(payment: Payment, order_public_id: str) -> PaymentOut:
    return PaymentOut(
        payment_id=payment.public_id,
        order_id=order_public_id,
        amount=money(payment.amount_paise),
        amount_received=money(payment.amount_received_paise),
        verified_by=payment.verified_by,
        verified_at=payment.verified_at,
    )


# ---- reads ------------------------------------------------------------------------------------
@router.get("/orders", response_model=SuccessEnvelope[OrderList], responses=ERRORS)
async def list_orders(
    principal: ReadOrders,
    db: Db,
    user_id: UserFilter = None,
    status: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")] = None,
    attention: bool | None = None,
    order_id: Annotated[str | None, Query(min_length=8, max_length=20)] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[OrderList]:
    """Every order (D-122): `attention=true` lists the locked orders that did not succeed, and
    `order_id` finds one order."""
    statement = (
        select(Order, Buyer.public_id.label("buyer"), Seller.public_id.label("seller"))
        .join(Buyer, Buyer.id == Order.buyer_user_id)
        .join(Seller, Seller.id == Order.seller_user_id)
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(
                or_(Order.buyer_user_id == uid, Order.seller_user_id == uid)
            )
        if status is not None:
            statement = statement.where(Order.status == status)
        if attention is not None:
            failed = Order.status.in_(NOT_SUCCESSFUL)
            statement = statement.where(failed if attention else ~failed)
        if order_id is not None:
            statement = statement.where(Order.public_id == public_id(order_id, "ORD"))
        rows, next_cursor = await page(
            session,
            statement,
            created=Order.created_at,
            key=Order.public_id,
            sort="admin_orders",
            cursor=cursor,
            limit=limit,
        )
    return success(
        OrderList(
            items=[_order_item(row.Order, row.buyer, row.seller) for row in rows],
            next_cursor=next_cursor,
        )
    )


@router.get("/orders/{order_id}", response_model=SuccessEnvelope[OrderDetail], responses=ERRORS)
async def get_order(
    order_id: PublicId, request: Request, principal: ReadOrders, db: Db
) -> SuccessEnvelope[OrderDetail]:
    async with db.transaction() as session:
        return success(await _order_detail(session, order_id, staff_view(request, principal)))


@router.get("/payments", response_model=SuccessEnvelope[PaymentList], responses=ERRORS)
async def list_payments(
    principal: ReadPayments,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[PaymentList]:
    statement = select(Payment, Order.public_id.label("order_public_id")).join(
        Order, Order.id == Payment.order_id
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(
                or_(Order.buyer_user_id == uid, Order.seller_user_id == uid)
            )
        rows, next_cursor = await page(
            session,
            statement,
            created=Payment.verified_at,
            key=Payment.public_id,
            sort="admin_payments",
            cursor=cursor,
            limit=limit,
        )
    return success(
        PaymentList(
            items=[_payment(row.Payment, row.order_public_id) for row in rows],
            next_cursor=next_cursor,
        )
    )


@router.get("/payment-evidence", response_model=SuccessEnvelope[EvidenceList], responses=ERRORS)
async def list_payment_evidence(
    principal: ReadPayments,
    db: Db,
    order_id: Annotated[str | None, Query(min_length=8, max_length=20)] = None,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[EvidenceList]:
    """Both parties' evidence with OCR readings and integrity signals (staff only, D-060)."""
    statement = _evidence_query()
    async with db.transaction() as session:
        if order_id is not None:
            statement = statement.where(Order.public_id == public_id(order_id, "ORD"))
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(PaymentEvidenceSubmission.submitted_by_user_id == uid)
        items, next_cursor = await _evidence(session, statement, cursor=cursor, limit=limit)
    return success(EvidenceList(items=items, next_cursor=next_cursor))


@router.get(
    "/payment-evidence/{evidence_id}/file",
    response_model=SuccessEnvelope[EvidenceFileOut],
    responses=ERRORS,
)
async def view_evidence_file(
    evidence_id: PublicId, request: Request, principal: ReadPayments, db: Db
) -> SuccessEnvelope[EvidenceFileOut]:
    """A 5-minute signed URL to the screenshot in the private evidence path (an audited view;
    never a permanent or public URL)."""
    storage: StorageServices | None = getattr(request.app.state, "storage_services", None)
    if storage is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    async with db.transaction() as session:
        row = (
            await session.execute(
                select(EvidenceFile)
                .join(
                    PaymentEvidenceSubmission,
                    PaymentEvidenceSubmission.upload_id == EvidenceFile.upload_id,
                )
                .where(PaymentEvidenceSubmission.public_id == public_id(evidence_id, "EVS"))
            )
        ).scalar_one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        deleted = await session.execute(
            select(EvidenceRetentionEvent.id).where(
                EvidenceRetentionEvent.evidence_file_id == row.id,
                EvidenceRetentionEvent.event_type == "DELETED",
            )
        )
        if deleted.first() is not None:
            raise AppError(
                ErrorCode.CONFLICT_STATE, "This screenshot was deleted after the order ended."
            )
        await record_audit(
            session,
            actor=principal.actor,
            action="evidence.viewed",
            resource_type="payment_evidence",
            resource_id=evidence_id.upper(),
        )
    url = storage.signer.signed_get(bucket=row.bucket, key=row.object_key, ttl=EVIDENCE_URL_TTL)
    return success(
        EvidenceFileOut(url=url, expires_at=staff_services(request).clock() + EVIDENCE_URL_TTL)
    )


@router.get("/verification", response_model=SuccessEnvelope[ReviewCaseList], responses=ERRORS)
async def review_queue(
    principal: ReadPayments,
    db: Db,
    status: Annotated[str | None, Query(pattern=r"^[A-Z_]{3,32}$")] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[ReviewCaseList]:
    """The payment-review queue: every case is decided by SUPER_ADMIN (D-080 item 1)."""
    statement = select(PaymentReviewCase, Order.public_id.label("order_public_id")).join(
        Order, Order.id == PaymentReviewCase.order_id
    )
    if status is not None:
        statement = statement.where(PaymentReviewCase.status == status)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=PaymentReviewCase.opened_at,
            key=PaymentReviewCase.public_id,
            sort="admin_review_cases",
            cursor=cursor,
            limit=limit,
        )
    return success(
        ReviewCaseList(
            items=[_case_item(row.PaymentReviewCase, row.order_public_id) for row in rows],
            next_cursor=next_cursor,
        )
    )


async def _case(session: AsyncSession, case_public_id: str) -> tuple[PaymentReviewCase, str]:
    row = (
        await session.execute(
            select(PaymentReviewCase, Order.public_id)
            .join(Order, Order.id == PaymentReviewCase.order_id)
            .where(PaymentReviewCase.public_id == public_id(case_public_id, "CASE"))
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return row[0], row[1]


@router.get(
    "/payment-review-cases/{case_id}",
    response_model=SuccessEnvelope[ReviewCaseDetail],
    responses=ERRORS,
)
async def get_review_case(
    case_id: PublicId, request: Request, principal: ReadPayments, db: Db
) -> SuccessEnvelope[ReviewCaseDetail]:
    async with db.transaction() as session:
        case, order_public_id = await _case(session, case_id)
        return success(
            ReviewCaseDetail(
                case=_case_item(case, order_public_id),
                order=await _order_detail(session, order_public_id, staff_view(request, principal)),
            )
        )


# ---- decisions --------------------------------------------------------------------------------
async def _status(session: AsyncSession, order_public_id: str) -> str:
    return str(
        (
            await session.execute(select(Order.status).where(Order.public_id == order_public_id))
        ).scalar_one()
    )


@router.post(
    "/payment-review-cases/{case_id}/decision",
    response_model=SuccessEnvelope[DecisionOut],
    responses=ERRORS,
)
async def decide_case(
    case_id: PublicId, body: DecisionIn, principal: Decide, idem: DecisionGuard
) -> JSONResponse:
    """VERIFY finalizes the order (§56) with the amount received; REJECT ends it (D-055)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        case, order_public_id = await _case(session, case_id)
        if body.decision == "VERIFY":
            if body.amount_received_paise is None:
                raise AppError(ErrorCode.VALIDATION_ERROR, "Enter the amount received.")
            await review.approve_payment(
                session,
                principal,
                order_public_id=order_public_id,
                amount_received_paise=body.amount_received_paise,
                reason=body.reason,
            )
        else:
            await review.reject_payment(
                session, principal, order_public_id=order_public_id, reason=body.reason
            )
        return IdempotentOutcome(
            200,
            DecisionOut(
                case_id=case.public_id,
                order_id=order_public_id,
                decision=body.decision,
                order_status=await _status(session, order_public_id),
            ),
        )

    return await idem.run(operation)


@router.post(
    "/payment-review-cases/{case_id}/request-evidence",
    response_model=SuccessEnvelope[ReviewCaseItem],
    responses=ERRORS,
)
async def request_evidence(
    case_id: PublicId, body: EvidenceRequestIn, principal: Decide, db: Db
) -> SuccessEnvelope[ReviewCaseItem]:
    """Ask a party for stronger evidence (§15)."""
    async with db.transaction() as session:
        _, order_public_id = await _case(session, case_id)
        await review.request_additional_evidence(
            session, principal, order_public_id=order_public_id, party=body.party, note=body.note
        )
        case, order_public_id = await _case(session, case_id)
        return success(_case_item(case, order_public_id))


@router.post(
    "/orders/{order_id}/open-review",
    response_model=SuccessEnvelope[OrderActionOut],
    responses=ERRORS,
)
async def open_review(
    order_id: PublicId, body: ReasonIn, principal: Decide, db: Db
) -> SuccessEnvelope[OrderActionOut]:
    """Open review on a party's request (D-068: staff act only after a party asks)."""
    async with db.transaction() as session:
        order, _, _ = await _order(session, order_id)
        case_public_id = await review.open_review_on_request(
            session, principal, order_public_id=order.public_id, reason=body.reason
        )
        return success(
            OrderActionOut(
                order_id=order.public_id,
                order_status=await _status(session, order.public_id),
                outcome=case_public_id,
            )
        )


@router.post(
    "/orders/{order_id}/cancel", response_model=SuccessEnvelope[OrderActionOut], responses=ERRORS
)
async def cancel_order(
    order_id: PublicId, body: CancelIn, principal: Decide, idem: CancelGuard
) -> JSONResponse:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        order, _, _ = await _order(session, order_id)
        await review.cancel_order(
            session,
            principal,
            order_public_id=order.public_id,
            reason_code=body.reason_code,
            reason=body.reason,
        )
        return IdempotentOutcome(
            200,
            OrderActionOut(
                order_id=order.public_id, order_status=await _status(session, order.public_id)
            ),
        )

    return await idem.run(operation)


@router.post(
    "/orders/{order_id}/verification/run",
    response_model=SuccessEnvelope[OrderActionOut],
    responses=ERRORS,
)
async def run_verification(
    order_id: PublicId, request: Request, principal: Decide, idem: RunGuard
) -> JSONResponse:
    """The staff re-run of ``TransactionVerificationService`` (PDF §59). It changes nothing it
    would not change on the worker's own pass: an order already verified and held stays held
    (its evidence cannot change, D-068)."""
    now = staff_services(request).clock()

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        order, _, _ = await _order(session, order_id)
        outcome = await TransactionVerificationService().verify_order(session, order.id, now)
        await record_audit(
            session,
            actor=principal.actor,
            action="verification.staff_run",
            resource_type="order",
            resource_id=order.public_id,
            after={"outcome": outcome},
        )
        return IdempotentOutcome(
            200,
            OrderActionOut(
                order_id=order.public_id,
                order_status=await _status(session, order.public_id),
                outcome=outcome,
            ),
        )

    return await idem.run(operation)


@router.post(
    "/orders/{order_id}/false-utr", response_model=SuccessEnvelope[FalseUtrOut], responses=ERRORS
)
async def mark_false_utr(
    order_id: PublicId, body: ReasonIn, principal: Penalties, db: Db
) -> SuccessEnvelope[FalseUtrOut]:
    """Mark the buyer's false-UTR incident (§21A, D-076 item 4): from the third, a penalty case
    opens for an amount the admin enters."""
    async with db.transaction() as session:
        order, _, _ = await _order(session, order_id)
        marked = await false_utr.mark_false_utr(
            session, principal, order_public_id=order.public_id, reason=body.reason
        )
        return success(
            FalseUtrOut(
                order_id=order.public_id,
                incident_id=marked.incident_id,
                incident_no=marked.incident_no,
                penalty_case_opened=marked.penalty_case_id is not None,
            )
        )
