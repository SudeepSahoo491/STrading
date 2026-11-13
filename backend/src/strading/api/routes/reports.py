"""Product reports (PDF §11, §33; owner decisions D-048, D-076 item 9).

``POST /v1/products/{product_id}/report`` reports a publicly available product. The report opens
or joins the product's review case and records a risk signal; it proves nothing and never hides a
listing or punishes anyone by itself. Needs the ``can_buy`` capability (an active account that
accepted the current terms). Repeating it returns the same open report.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request
from pydantic import Field, StringConstraints

from strading.api.routes.schemas import error_responses
from strading.api.routes.support import upload_grants
from strading.auth.context import AuthContext
from strading.auth.dependencies import require_capability
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.reports.service import ReportService

router = APIRouter(prefix="/v1", tags=["reports"])

ReportCategory = Literal[
    "UNUSUALLY_HIGH_PRICE",
    "MISLEADING_PRODUCT",
    "POOR_QUALITY",
    "STOLEN_CONTENT",
    "COPYRIGHT_INFRINGEMENT",
    "UNAUTHORIZED_RESALE",
    "FAKE_OWNERSHIP",
    "PIRACY",
    "PROHIBITED_CONTENT",
    "ILLEGAL_CONTENT",
    "DUPLICATE_PRODUCT",
    "FRAUD",
    "OTHER",
]


class ReportIn(StrictModel):
    category: ReportCategory
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    listing_id: str | None = Field(default=None, max_length=32)
    # P9 (D-078): up to five support-attachment uploads as file evidence.
    attachment_upload_ids: Annotated[
        list[Annotated[str, Field(max_length=32)]], Field(max_length=5)
    ] = Field(default_factory=list)


class ReportOut(StrictModel):
    report_id: str
    status: str
    message: str = (
        "Thank you. The report was sent for review. It does not mean the product is illegal."
    )


def report_service(request: Request) -> ReportService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return ReportService(db, upload_grants(request))


Reports = Annotated[ReportService, Depends(report_service)]
Reporter = Annotated[AuthContext, Depends(require_capability("can_buy"))]


@router.post(
    "/products/{product_id}/report",
    response_model=SuccessEnvelope[ReportOut],
    responses=error_responses(401, 403, 404, 409, 422, 429, 503),
)
async def report_product(
    body: ReportIn,
    auth: Reporter,
    service: Reports,
    product_id: Annotated[str, Path(max_length=32)],
) -> SuccessEnvelope[ReportOut]:
    result = await service.report(
        auth,
        product_public_id=product_id,
        category=body.category,
        reason=body.reason,
        listing_public_id=body.listing_id,
        attachment_upload_ids=body.attachment_upload_ids,
    )
    return success(ReportOut(report_id=result.report_id, status=result.status))
