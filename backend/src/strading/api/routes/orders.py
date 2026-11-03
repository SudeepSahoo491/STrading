"""Orders, manual payment evidence and verification status (PDF §14–§17, §57, §59, §62; owner
decisions D-055 to D-062).

* ``POST /v1/orders`` needs a bearer token, the ``can_buy`` capability (D-031), a passing Play
  Integrity verdict and an ``Idempotency-Key`` (§57). The body is the listing and the route
  only; the amount, reward, destination and instruction are the server's (§14).
* Every order endpoint answers only the order's buyer and seller; anyone else gets ``404``
  (§50). Mutations need an ``Idempotency-Key`` scoped to the order's path.
* Verification is automatic (D-060) or staff-decided; there is no consumer endpoint that runs
  or decides it. Staff decisions are service-layer use cases until the admin API (P10).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.order_schemas import (
    AdditionalEvidenceIn,
    CancelIn,
    EvidenceIn,
    FileIn,
    NotReceivedIn,
    OrderCreateIn,
    SellerEvidenceIn,
)
from strading.api.routes.schemas import error_responses
from strading.auth.context import AuthContext
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    IntegrityCheck,
    auth_services,
    authenticated_principal,
    require_capability,
)
from strading.core.envelope import SuccessEnvelope, success
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.orders.evidence import EvidenceService
from strading.orders.service import OrderService
from strading.orders.views import (
    EvidenceSubmissionOut,
    OrderListOut,
    OrderOut,
    ReviewEvidenceOut,
    StatementOut,
    VerificationStatusOut,
)
from strading.products.views import UploadOut

router = APIRouter(prefix="/v1", tags=["orders"])

_WRITE_ERRORS = error_responses(401, 403, 404, 409, 422, 429, 503)
_READ_ERRORS = error_responses(401, 404, 422, 503)


def order_service(request: Request) -> OrderService:
    return OrderService(
        request.app.state.db,
        auth_services(request),
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
        getattr(request.app.state, "payment_vault", None),
    )


def evidence_service(request: Request) -> EvidenceService:
    return EvidenceService(
        auth_services(request),
        getattr(request.app.state, "storage_services", None),
        request.app.state.settings,
    )


Orders = Annotated[OrderService, Depends(order_service)]
Evidence = Annotated[EvidenceService, Depends(evidence_service)]
Buyer = Annotated[AuthContext, Depends(require_capability("can_buy"))]


CreateGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("orders.create", authenticated_principal, scope_to_path=False)),
]
EvidenceUploadGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("orders.evidence_upload", authenticated_principal, scope_to_path=True)),
]
BuyerEvidenceGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("orders.buyer_evidence", authenticated_principal, scope_to_path=True)),
]
SellerEvidenceGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("orders.seller_evidence", authenticated_principal, scope_to_path=True)),
]
NotReceivedGuard = Annotated[
    IdempotencyGuard,
    Depends(
        idempotency("orders.payment_not_received", authenticated_principal, scope_to_path=True)
    ),
]
CancelGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("orders.cancel", authenticated_principal, scope_to_path=True)),
]
VerificationRequestGuard = Annotated[
    IdempotencyGuard,
    Depends(
        idempotency("orders.verification_request", authenticated_principal, scope_to_path=True)
    ),
]
ReviewUploadGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("review.evidence_upload", authenticated_principal, scope_to_path=True)),
]
ReviewEvidenceGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("review.additional_evidence", authenticated_principal, scope_to_path=True)),
]


@router.post(
    "/orders", status_code=201, response_model=SuccessEnvelope[OrderOut], responses=_WRITE_ERRORS
)
async def create_order(
    body: OrderCreateIn, auth: Buyer, service: Orders, guard: CreateGuard, _: IntegrityCheck
) -> Any:
    """Lock the listing for 29 minutes and freeze one exact payment instruction (§14, D-056)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.create_order(
                session,
                auth,
                listing_public_id=body.listing_id,
                payment_route=body.payment_route,
            ),
        )

    return await guard.run(operation)


@router.get(
    "/orders",
    response_model=SuccessEnvelope[OrderListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_orders(
    auth: CurrentAuth,
    service: Orders,
    role: Literal["BUYER", "SELLER"] | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SuccessEnvelope[OrderListOut]:
    return success(await service.list_orders(auth, role=role, cursor=cursor, limit=limit))


@router.get(
    "/orders/{order_id}",
    response_model=SuccessEnvelope[OrderOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_order(order_id: str, auth: CurrentAuth, service: Orders) -> SuccessEnvelope[OrderOut]:
    """The authoritative status; the app re-fetches and never assumes success (§62)."""
    return success(await service.get_order(auth, order_id))


@router.get(
    "/orders/{order_id}/verification-status",
    response_model=SuccessEnvelope[VerificationStatusOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def verification_status(
    order_id: str, auth: CurrentAuth, service: Orders
) -> SuccessEnvelope[VerificationStatusOut]:
    return success(await service.verification_status(auth, order_id))


@router.get(
    "/transaction-verification/{order_id}",
    response_model=SuccessEnvelope[VerificationStatusOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def transaction_verification(
    order_id: str, auth: CurrentAuth, service: Orders
) -> SuccessEnvelope[VerificationStatusOut]:
    """The buyer's and seller's summary. No checks, scores or signals are ever shown (§16)."""
    return success(await service.verification_status(auth, order_id))


@router.post(
    "/orders/{order_id}/verification/request",
    response_model=SuccessEnvelope[VerificationStatusOut],
    responses=_WRITE_ERRORS,
)
async def request_verification(
    order_id: str, auth: CurrentAuth, service: Orders, guard: VerificationRequestGuard
) -> Any:
    """Ask staff to review an order whose payment details did not match automatically
    (owner, D-068). Verification itself runs automatically (D-060); a mismatch is held, and
    only this explicit request (or staff acting on a customer's request) opens review."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(200, await service.request_help(session, auth, order_id))

    return await guard.run(operation)


@router.post(
    "/orders/{order_id}/evidence-uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses=_WRITE_ERRORS,
)
async def evidence_upload(
    order_id: str,
    body: FileIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: EvidenceUploadGuard,
    _: IntegrityCheck,
) -> Any:
    """A signed PUT for the payment screenshot, bound to this order, user and role."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.issue_evidence_upload(
                session,
                auth,
                order_id,
                content_type=body.content_type,
                file_name=body.file_name,
                size_bytes=body.size_bytes,
            ),
        )

    return await guard.run(operation)


async def _submit(
    service: EvidenceService,
    guard: IdempotencyGuard,
    auth: AuthContext,
    order_id: str,
    body: EvidenceIn,
    role: str,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.submit(
                session,
                auth,
                order_id,
                role=role,
                utr=body.utr,
                amount_paise=body.amount_paise,
                payment_route=body.payment_route,
                upload_public_id=body.upload_id,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/orders/{order_id}/buyer-payment-evidence",
    status_code=201,
    response_model=SuccessEnvelope[EvidenceSubmissionOut],
    responses=_WRITE_ERRORS,
)
async def buyer_payment_evidence(
    order_id: str,
    body: EvidenceIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: BuyerEvidenceGuard,
    _: IntegrityCheck,
) -> Any:
    """UTR, amount paid, route and screenshot. "Payment evidence submitted. Verification
    pending." Acceptance must complete within the 29-minute order lock (D-056)."""
    return await _submit(service, guard, auth, order_id, body, "BUYER")


@router.post(
    "/orders/{order_id}/seller-payment-evidence",
    status_code=201,
    response_model=SuccessEnvelope[EvidenceSubmissionOut],
    responses=_WRITE_ERRORS,
)
async def seller_payment_evidence(
    order_id: str,
    body: SellerEvidenceIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: SellerEvidenceGuard,
    _: IntegrityCheck,
) -> Any:
    """UTR, route and screenshot; the amount is read from the screenshot (D-111). Refused until
    the buyer's evidence has been accepted (D-055 item a)."""
    return await _submit(service, guard, auth, order_id, body, "SELLER")


@router.post(
    "/orders/{order_id}/payment-not-received",
    response_model=SuccessEnvelope[StatementOut],
    responses=_WRITE_ERRORS,
)
async def payment_not_received(
    order_id: str,
    body: NotReceivedIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: NotReceivedGuard,
) -> Any:
    """The seller's statement (D-059 item e): a review signal only, never the required
    evidence; it does not stop the seller timeout or change the order."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200, await service.payment_not_received(session, auth, order_id, note=body.note)
        )

    return await guard.run(operation)


@router.post(
    "/orders/{order_id}/cancel", response_model=SuccessEnvelope[OrderOut], responses=_WRITE_ERRORS
)
async def cancel_order(
    order_id: str, body: CancelIn, auth: CurrentAuth, service: Orders, guard: CancelGuard
) -> Any:
    """The buyer only, only before submitting evidence (D-055 item b), at most 4 per hour (§17)."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            200,
            await service.cancel(
                session, auth, order_id, reason_code=body.reason_code, reason_text=body.reason_text
            ),
        )

    return await guard.run(operation)


@router.post(
    "/payment-review-cases/{case_id}/evidence-uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses=_WRITE_ERRORS,
)
async def review_evidence_upload(
    case_id: str,
    body: FileIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: ReviewUploadGuard,
    _: IntegrityCheck,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.issue_additional_upload(
                session,
                auth,
                case_id,
                content_type=body.content_type,
                file_name=body.file_name,
                size_bytes=body.size_bytes,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/payment-review-cases/{case_id}/additional-evidence",
    status_code=201,
    response_model=SuccessEnvelope[ReviewEvidenceOut],
    responses=_WRITE_ERRORS,
)
async def additional_evidence(
    case_id: str,
    body: AdditionalEvidenceIn,
    auth: CurrentAuth,
    service: Evidence,
    guard: ReviewEvidenceGuard,
    _: IntegrityCheck,
) -> Any:
    """Stronger evidence staff asked for (§15). The order state does not change."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.submit_additional(
                session,
                auth,
                case_id,
                upload_public_ids=body.upload_ids,
                utr=body.utr,
                note=body.note,
            ),
        )

    return await guard.run(operation)
