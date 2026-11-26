"""Product reports (PDF §11, §33; owner decisions D-048, D-076 item 9; D-077).

``POST /v1/products/{id}/report`` lets a user report a publicly available (approved) product
with one of the §11/§33 categories and a written reason. A report:

* opens (or joins) the product's non-blocking ``PRODUCT_REPORT`` review case;
* records a LOW ``PRODUCT_REPORTED`` risk signal;
* proves nothing and punishes nobody: no listing is hidden, no balance changes, no status
  changes (§11 "does not automatically mean the product is illegal"; §40).

Staff decide (``reports.staff``; the endpoint is P10): only they can make a case blocking, which
then holds the product's listings. One open report per reporter and product: repeating it
returns the same report. A creator cannot report their own product. At most
``MAX_REPORTS_PER_HOUR`` reports per user per hour. P8 records the written reason; P9 adds up to
five file attachments (the support-attachment formats, owner D-078), bound to the report and
processed by the media pipeline; repeating an open report adds the files to it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from strading.audit.writer import Actor, record_audit
from strading.auth.context import AuthContext
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.engine import Database
from strading.db.models.conduct import REVIEW_OPEN, ContentReport
from strading.db.models.listings import Listing
from strading.db.models.products import LIVE_PRODUCT_STATUSES, Product
from strading.db.public_ids import insert_with_public_id, violated_constraint
from strading.fraud import risk, signals
from strading.ops.outbox import enqueue_event
from strading.support import attachments
from strading.support.uploads import UploadGrants

MAX_REPORTS_PER_HOUR: Final = 20


@dataclass(frozen=True, slots=True)
class ReportResult:
    report_id: str
    status: str
    created: bool


def _public(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


class ReportService:
    def __init__(self, db: Database, grants: UploadGrants | None = None) -> None:
        self._db = db
        self._grants = grants

    async def report(
        self,
        auth: AuthContext,
        *,
        product_public_id: str,
        category: str,
        reason: str,
        listing_public_id: str | None,
        attachment_upload_ids: list[str] | None = None,
    ) -> ReportResult:
        uploads = attachment_upload_ids or []
        if uploads and self._grants is None:
            raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
        actor = Actor("USER", auth.user_public_id)
        async with self._db.transaction() as session:
            product = (
                await session.execute(
                    select(Product.id, Product.creator_user_id, Product.status).where(
                        Product.public_id == _public(product_public_id, "PRD")
                    )
                )
            ).one_or_none()
            if product is None or product.status not in LIVE_PRODUCT_STATUSES:
                raise AppError(ErrorCode.NOT_FOUND)
            if product.creator_user_id == auth.user_id:
                raise AppError(ErrorCode.CONFLICT_STATE, "You cannot report your own product.")
            listing_id: uuid.UUID | None = None
            if listing_public_id is not None:
                listing_id = (
                    await session.execute(
                        select(Listing.id).where(
                            Listing.public_id == _public(listing_public_id, "LST"),
                            Listing.product_id == product.id,
                        )
                    )
                ).scalar_one_or_none()
                if listing_id is None:
                    raise AppError(ErrorCode.NOT_FOUND)
            existing = (
                await session.execute(
                    select(ContentReport.id, ContentReport.public_id, ContentReport.status).where(
                        ContentReport.reporter_user_id == auth.user_id,
                        ContentReport.product_id == product.id,
                        ContentReport.status.in_(REVIEW_OPEN),
                    )
                )
            ).one_or_none()
            if existing is not None:
                if uploads and self._grants is not None:
                    await attachments.bind(
                        session, self._grants, auth, uploads, report_id=existing.id
                    )
                return ReportResult(existing.public_id, existing.status, created=False)
            recent: int = (
                await session.execute(
                    select(func.count())
                    .select_from(ContentReport)
                    .where(
                        ContentReport.reporter_user_id == auth.user_id,
                        ContentReport.created_at >= func.now() - timedelta(hours=1),
                    )
                )
            ).scalar_one()
            if recent >= MAX_REPORTS_PER_HOUR:
                raise AppError(ErrorCode.RATE_LIMITED)
            case_id, case_public, _ = await risk.open_case(
                session,
                subject_type="PRODUCT",
                subject_id=product.id,
                reason_code="PRODUCT_REPORT",
                risk_class=None,
                blocking=False,
                detail={},
                actor=actor,
            )
            report_id = uuid7()
            try:
                report_public = await insert_with_public_id(
                    session,
                    "RPT",
                    lambda pid: pg_insert(ContentReport).values(
                        id=report_id,
                        public_id=pid,
                        product_id=product.id,
                        listing_id=listing_id,
                        reporter_user_id=auth.user_id,
                        category=category,
                        reason=reason,
                        review_case_id=case_id,
                    ),
                    constraint="uq_content_reports_public_id",
                )
            except IntegrityError as exc:  # a concurrent duplicate from the same reporter
                if violated_constraint(exc) != "uq_content_reports_reporter_product_open":
                    raise
                raise AppError(ErrorCode.CONFLICT_STATE, "This report is already open.") from None
            if uploads and self._grants is not None:
                await attachments.bind(session, self._grants, auth, uploads, report_id=report_id)
            await signals.record(
                session,
                code="PRODUCT_REPORTED",
                severity="LOW",
                user_id=product.creator_user_id,
                related_user_id=auth.user_id,
                product_id=product.id,
                listing_id=listing_id,
                dedupe_key=f"PRODUCT_REPORTED:{report_public}",
                detail={"category": category},
            )
            await record_audit(
                session,
                actor=actor,
                action="product.reported",
                resource_type="product",
                resource_id=_public(product_public_id, "PRD"),
                after={"report_id": report_public, "category": category, "case_id": case_public},
            )
            await enqueue_event(
                session,
                aggregate_type="product",
                aggregate_id=_public(product_public_id, "PRD"),
                event_type="product.reported",
                payload={"report_id": report_public, "case_id": case_public},
            )
        return ReportResult(report_public, "OPEN", created=True)
