"""Review moderation (PDF §74; owner decisions D-078; D-079). Service layer with no endpoint
(the admin API is P10); admin database role; MODERATOR, ADMIN and SUPER_ADMIN.

Moderation only hides and unhides a review, with a reason code and a written reason. A review is
never deleted and its text never changes. Being negative is not a reason: the codes are spam,
abusive language, personal data, illegal content, off-topic and manipulation (§74 "do not delete
legitimate negative reviews merely because they criticize a product").
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import record_audit
from strading.auth.staff import MODERATION_ROLES, require_staff_role
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.db.models.reviews import REVIEW_HIDE_REASONS, ProductReview, ReviewModerationEvent
from strading.support.uploads import public_id

HideReason = Literal[
    "SPAM", "ABUSIVE_LANGUAGE", "PERSONAL_DATA", "ILLEGAL_CONTENT", "OFF_TOPIC", "MANIPULATION"
]


def _reason(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 2000:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A moderation decision needs a reason.")
    return cleaned


async def _review(session: AsyncSession, review_public_id: str) -> ProductReview:
    review = (
        await session.execute(
            select(ProductReview)
            .where(ProductReview.public_id == public_id(review_public_id, "REV"))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if review is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return review


async def hide_review(
    session: AsyncSession,
    principal: object,
    *,
    review_public_id: str,
    reason_code: HideReason,
    reason: str,
) -> None:
    staff = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    if reason_code not in REVIEW_HIDE_REASONS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "A review is hidden only for a listed reason.")
    review = await _review(session, review_public_id)
    if review.status == "HIDDEN":
        raise AppError(ErrorCode.CONFLICT_STATE, "This review is already hidden.")
    await session.execute(
        update(ProductReview)
        .where(ProductReview.id == review.id)
        .values(
            status="HIDDEN",
            moderation_reason_code=reason_code,
            moderated_by=staff.staff_id,
            moderated_at=func.now(),
            updated_at=func.now(),
        )
    )
    await session.execute(
        pg_insert(ReviewModerationEvent).values(
            id=uuid7(),
            review_id=review.id,
            action="HIDE",
            reason_code=reason_code,
            reason=reason,
            staff_id=staff.staff_id,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="review.hidden",
        resource_type="product_review",
        resource_id=review.public_id,
        before={"status": "VISIBLE"},
        after={"status": "HIDDEN", "reason_code": reason_code},
        reason=reason,
    )


async def unhide_review(
    session: AsyncSession, principal: object, *, review_public_id: str, reason: str
) -> None:
    staff = require_staff_role(principal, MODERATION_ROLES)
    reason = _reason(reason)
    review = await _review(session, review_public_id)
    if review.status != "HIDDEN":
        raise AppError(ErrorCode.CONFLICT_STATE, "This review is not hidden.")
    await session.execute(
        update(ProductReview)
        .where(ProductReview.id == review.id)
        .values(
            status="VISIBLE",
            moderation_reason_code=None,
            moderated_by=staff.staff_id,
            moderated_at=func.now(),
            updated_at=func.now(),
        )
    )
    await session.execute(
        pg_insert(ReviewModerationEvent).values(
            id=uuid7(),
            review_id=review.id,
            action="UNHIDE",
            reason=reason,
            staff_id=staff.staff_id,
        )
    )
    await record_audit(
        session,
        actor=staff.actor,
        action="review.unhidden",
        resource_type="product_review",
        resource_id=review.public_id,
        before={"status": "HIDDEN", "reason_code": review.moderation_reason_code},
        after={"status": "VISIBLE"},
        reason=reason,
    )
