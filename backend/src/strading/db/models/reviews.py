"""Product reviews (PDF §74; owner decisions D-078; engineering specifics D-079). Built by
migration ``0011_support_refunds_notices``.

* ``ProductReview`` (never deleted): one per completed purchase and one per reviewer and
  product; never by the product's creator or the order's seller. The content never changes;
  moderation only hides and unhides it (a database guard).
* ``ReviewModerationEvent`` (append-only): every hide and unhide, with its reason.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

# Reasons a review may be hidden. Being negative is deliberately not one of them (§74).
REVIEW_HIDE_REASONS = (
    "SPAM",
    "ABUSIVE_LANGUAGE",
    "PERSONAL_DATA",
    "ILLEGAL_CONTENT",
    "OFF_TOPIC",
    "MANIPULATION",
)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductReview(Base):
    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint("product_id", "reviewer_user_id"),
        Index(
            "ix_product_reviews_product_visible",
            "product_id",
            "created_at",
            postgresql_where=sql_text("status = 'VISIBLE'"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    reviewer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    rating: Mapped[int] = mapped_column(SmallInteger)
    body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), server_default="VISIBLE")
    moderation_reason_code: Mapped[str | None] = mapped_column(String(24))
    moderated_by: Mapped[str | None] = mapped_column(String(32))
    moderated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class ReviewModerationEvent(Base):
    __tablename__ = "review_moderation_events"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    review_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_reviews.id")
    )
    action: Mapped[str] = mapped_column(String(8))
    reason_code: Mapped[str | None] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(Text)
    staff_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
