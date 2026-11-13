"""Staff decisions on product-report cases (PDF §11, §33; owner decisions D-076 items 5 and 9;
D-077). Service layer with no endpoint (the admin API is P10); admin database role.

* ``escalate``: mark the product's report case ``UNDER_REVIEW`` or ``ACTION_REQUIRED`` and,
  when staff judge it blocking (for example a credible copyright claim), make it **blocking**:
  new listings of the product then fail the ``BLOCKING_CASES`` check, and its published
  listings are held (``FROZEN``, out of discovery) until the case closes. A listing held by an
  order is left to the order.
* ``close``: resolve or reject the case and its reports. Closing never republishes a listing by
  itself; a held listing returns through the listing review.

A report never punishes anyone by itself; these are human decisions, audited with reasons.
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import MODERATION_ROLES, StaffPrincipal, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id
from strading.db.models.conduct import REVIEW_OPEN, ContentReport, RiskReviewCase
from strading.db.models.listings import Listing
from strading.db.models.products import Product
from strading.listings import lifecycle
from strading.ops.outbox import enqueue_event

SOURCE: Final = "P8_REPORT_CASE"


def _reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A decision needs a reason.")
    return cleaned


async def _case(session: AsyncSession, case_public_id: str) -> RiskReviewCase:
    try:
        public_id = normalize_public_id(case_public_id, expected_prefix="CASE")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    case = (
        await session.execute(
            select(RiskReviewCase)
            .where(
                RiskReviewCase.public_id == public_id,
                RiskReviewCase.subject_type == "PRODUCT",
                RiskReviewCase.reason_code == "PRODUCT_REPORT",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if case is None:
        raise AppError(ErrorCode.NOT_FOUND)
    if case.status not in REVIEW_OPEN:
        raise AppError(ErrorCode.CONFLICT_STATE, "This case is already closed.")
    return case


async def escalate(
    session: AsyncSession,
    principal: object,
    *,
    case_public_id: str,
    status: Literal["UNDER_REVIEW", "ACTION_REQUIRED"],
    blocking: bool,
    reason: str,
) -> list[str]:
    """Returns the public IDs of the listings held by this decision."""
    staff: StaffPrincipal = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    case = await _case(session, case_public_id)
    await session.execute(
        update(RiskReviewCase)
        .where(RiskReviewCase.id == case.id)
        .values(status=status, blocking=blocking, updated_at=func.now())
    )
    await session.execute(
        update(ContentReport)
        .where(ContentReport.review_case_id == case.id, ContentReport.status.in_(REVIEW_OPEN))
        .values(status=status, updated_at=func.now())
    )
    held: list[str] = []
    if blocking:
        listings = (
            await session.execute(
                select(Listing.id, Listing.public_id).where(
                    Listing.product_id == case.subject_id,
                    Listing.status.in_(("PENDING_CONTROLS", "PUBLISHED")),
                )
            )
        ).all()
        for listing in listings:
            await lifecycle.record_control_results(
                session,
                listing_id=listing.id,
                results=[("BLOCKING_CASES", "FAILED", SOURCE)],
                actor=staff.actor,
            )
            held.append(listing.public_id)
    await record_audit(
        session,
        actor=staff.actor,
        action="report.case_escalated",
        resource_type="risk_review_case",
        resource_id=case.public_id,
        after={"status": status, "blocking": blocking, "listings_held": held},
        reason=reason,
    )
    return held


async def _block_product(
    session: AsyncSession, staff: StaffPrincipal, product_id: uuid.UUID, reason: str
) -> None:
    """D-118: the product can no longer be sold, its open listings end, each seller is told why
    and gets back the selling capacity the listing held."""
    await session.execute(
        update(Product)
        .where(Product.id == product_id)
        .values(status="FROZEN", updated_at=func.now())
    )
    listings = (
        await session.execute(
            select(Listing.id, Listing.public_id, Listing.seller_user_id).where(
                Listing.product_id == product_id,
                Listing.status.in_(("DRAFT", "PENDING_CONTROLS", "PUBLISHED", "FROZEN")),
            )
        )
    ).all()
    for listing in listings:
        await lifecycle.cancel_blocked(
            session, listing_id=listing.id, seller_id=listing.seller_user_id, actor=staff.actor
        )
        await enqueue_event(
            session,
            aggregate_type="listing",
            aggregate_id=listing.public_id,
            event_type="listing.blocked",
            payload={"listing_id": listing.public_id, "reason": reason},
        )
    await record_audit(
        session,
        actor=staff.actor,
        action="report.product_blocked",
        resource_type="product",
        resource_id=str(product_id),
        after={"status": "FROZEN", "listings_cancelled": [row.public_id for row in listings]},
        reason=reason,
    )


async def close(
    session: AsyncSession,
    principal: object,
    *,
    case_public_id: str,
    outcome: Literal["RESOLVED", "REJECTED"],
    reason: str,
    block_product: bool = False,
) -> None:
    staff: StaffPrincipal = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    case = await _case(session, case_public_id)
    if block_product:
        if outcome != "RESOLVED":
            raise AppError(ErrorCode.VALIDATION_ERROR, "Only an upheld report can block a product.")
        await _block_product(session, staff, case.subject_id, reason)
    await session.execute(
        update(RiskReviewCase)
        .where(RiskReviewCase.id == case.id)
        .values(
            status=outcome,
            decision="REPORT_UPHELD" if outcome == "RESOLVED" else "REPORT_DISMISSED",
            decision_reason=reason,
            decided_by=staff.staff_id,
            decided_at=func.now(),
            updated_at=func.now(),
        )
    )
    closed = (
        (
            await session.execute(
                update(ContentReport)
                .where(
                    ContentReport.review_case_id == case.id,
                    ContentReport.status.in_(REVIEW_OPEN),
                )
                .values(status=outcome, updated_at=func.now())
                .returning(ContentReport.public_id)
            )
        )
        .scalars()
        .all()
    )
    # P9 (§80): each reporter sees "Report resolved" in the Message Box report section.
    await enqueue_event(
        session,
        aggregate_type="risk_review_case",
        aggregate_id=case.public_id,
        event_type="report.case_closed",
        payload={"case_id": case.public_id, "report_ids": sorted(closed), "outcome": outcome},
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="report.case_closed",
        resource_type="risk_review_case",
        resource_id=case.public_id,
        after={"outcome": outcome},
        reason=reason,
    )
