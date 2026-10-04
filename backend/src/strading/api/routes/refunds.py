"""Refund cases for the buyer and the seller (PDF §64; owner decisions D-078; D-079).

* ``GET /v1/refunds`` and ``GET /v1/refunds/{id}``: the caller's cases (others get ``404``).
* ``POST /v1/refunds/{id}/evidence-uploads`` and ``POST /v1/refunds/{id}/evidence``: the
  instructed seller's refund evidence (Play Integrity and ``Idempotency-Key`` required).

There is no consumer endpoint that requests, approves or issues a refund: the buyer contacts
Customer Care, staff decide, and STrading never moves money (§64: never let the app directly
issue or authorize a refund).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.order_schemas import FileIn
from strading.api.routes.schemas import error_responses
from strading.api.routes.support import upload_grants
from strading.auth.dependencies import (
    READ_LIMIT,
    CurrentAuth,
    IntegrityCheck,
    authenticated_principal,
)
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.products.views import UploadOut
from strading.refunds.service import RefundService
from strading.refunds.views import RefundCaseOut, RefundEvidenceSubmittedOut, RefundListOut

router = APIRouter(prefix="/v1/refunds", tags=["refunds"])
_WRITE_ERRORS = error_responses(401, 403, 404, 409, 422, 429, 503)
_READ_ERRORS = error_responses(401, 404, 422, 503)
RefundId = Annotated[str, Path(max_length=32)]


class RefundEvidenceIn(StrictModel):
    upload_ids: Annotated[
        list[Annotated[str, Field(max_length=32)]], Field(min_length=1, max_length=5)
    ]
    utr: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


def refund_service(request: Request) -> RefundService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return RefundService(db, upload_grants(request))


Refunds = Annotated[RefundService, Depends(refund_service)]
UploadGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("refunds.evidence_upload", authenticated_principal, scope_to_path=True)),
]
EvidenceGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("refunds.evidence", authenticated_principal, scope_to_path=True)),
]


@router.get(
    "",
    response_model=SuccessEnvelope[RefundListOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def list_refunds(
    auth: CurrentAuth, service: Refunds, limit: Annotated[int, Query(ge=1, le=50)] = 20
) -> SuccessEnvelope[RefundListOut]:
    return success(await service.list_cases(auth, limit=limit))


@router.get(
    "/{refund_id}",
    response_model=SuccessEnvelope[RefundCaseOut],
    responses=_READ_ERRORS,
    dependencies=[READ_LIMIT],
)
async def get_refund(
    refund_id: RefundId, auth: CurrentAuth, service: Refunds
) -> SuccessEnvelope[RefundCaseOut]:
    return success(await service.get(auth, refund_id))


@router.post(
    "/{refund_id}/evidence-uploads",
    status_code=201,
    response_model=SuccessEnvelope[UploadOut],
    responses=_WRITE_ERRORS,
)
async def refund_evidence_upload(
    refund_id: RefundId,
    body: FileIn,
    auth: CurrentAuth,
    service: Refunds,
    guard: UploadGuard,
    _: IntegrityCheck,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.issue_evidence_upload(
                session,
                auth,
                refund_id,
                content_type=body.content_type,
                file_name=body.file_name,
                size_bytes=body.size_bytes,
            ),
        )

    return await guard.run(operation)


@router.post(
    "/{refund_id}/evidence",
    status_code=201,
    response_model=SuccessEnvelope[RefundEvidenceSubmittedOut],
    responses=_WRITE_ERRORS,
)
async def submit_refund_evidence(
    refund_id: RefundId,
    body: RefundEvidenceIn,
    auth: CurrentAuth,
    service: Refunds,
    guard: EvidenceGuard,
    _: IntegrityCheck,
) -> Any:
    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(
            201,
            await service.submit_evidence(
                session,
                auth,
                refund_id,
                upload_public_ids=body.upload_ids,
                utr=body.utr or None,
                note=body.note or None,
            ),
        )

    return await guard.run(operation)
