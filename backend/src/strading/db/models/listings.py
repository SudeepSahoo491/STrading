"""Listings, their status history and control results (PDF §7, §8, §13, §28, §76; D-049).

* **One copy per listing** (D-049 item 2): a buyer's hold moves it to ``LOCKED`` for exactly
  one buyer; a verified sale (P6) moves it to ``SOLD`` for good.
* The product version is fixed when the listing is created. The consumer API has no grant
  to change it, the seller, the product, the listing type or the source licence, so a
  metadata edit can never swap the content (D-049 item 6).
* ``PUBLISHED`` needs every required control to have passed. P8-owned controls are recorded
  as ``PENDING_CONTROL`` and never count as passed (D-049 item 9). A trigger in migration
  0007 enforces the transitions and the control rule for every role.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

LISTING_TYPES = ("ORIGINAL", "RESALE")
LISTING_STATUSES = (
    "DRAFT",
    "PENDING_CONTROLS",
    "PUBLISHED",
    "LOCKED",
    "SOLD",
    "CANCELLED",
    "FROZEN",
    "REMOVED",
)
TERMINAL_STATUSES = frozenset({"SOLD", "CANCELLED", "REMOVED"})
CONTROL_RESULTS = ("PASSED", "FAILED", "PENDING_CONTROL")
CAPACITY_MODELS = ("ITEM_BOUND", "POOLED")
DISPLAY_TITLE_MAX = 120
DISPLAY_DESCRIPTION_MAX = 5000
_ACTIVE_FOR_LICENCE = "status IN ('DRAFT', 'PENDING_CONTROLS', 'PUBLISHED', 'LOCKED', 'FROZEN')"
_AVAILABLE = "status IN ('PUBLISHED', 'LOCKED')"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint(_in("listing_type", LISTING_TYPES), name="listing_type"),
        CheckConstraint(_in("status", LISTING_STATUSES), name="status"),
        CheckConstraint(
            f"capacity_model_snapshot IS NULL OR {_in('capacity_model_snapshot', CAPACITY_MODELS)}",
            name="capacity_model_snapshot",
        ),
        CheckConstraint("price_paise > 0", name="price_positive"),
        CheckConstraint(
            "max_allowed_price_paise_at_publish IS NULL OR max_allowed_price_paise_at_publish > 0",
            name="max_allowed_positive",
        ),
        CheckConstraint(
            "(listing_type = 'RESALE') = (source_license_id IS NOT NULL)",
            name="resale_has_licence",
        ),
        CheckConstraint(
            "(status = 'LOCKED') = (hold_token IS NOT NULL) "
            "AND (hold_token IS NULL) = (hold_buyer_user_id IS NULL) "
            "AND (hold_token IS NULL) = (hold_expires_at IS NULL) "
            "AND (hold_token IS NULL) = (held_at IS NULL)",
            name="hold_iff_locked",
        ),
        CheckConstraint("hold_buyer_user_id <> seller_user_id", name="not_held_by_seller"),
        CheckConstraint(
            "display_title IS NULL OR char_length(btrim(display_title)) BETWEEN 1 AND 120",
            name="display_title_length",
        ),
        CheckConstraint(
            "display_description IS NULL OR char_length(display_description) <= 5000",
            name="display_description_length",
        ),
        CheckConstraint("status <> 'SOLD' OR sale_order_id IS NOT NULL", name="sold_has_order"),
        CheckConstraint(
            "price_policy_version >= 1 AND licence_type_policy_version >= 1",
            name="policy_versions_positive",
        ),
        Index(
            "ix_listings_discovery_price",
            "price_paise",
            "id",
            postgresql_where=text(_AVAILABLE),
        ),
        Index(
            "ix_listings_discovery_published",
            "published_at",
            "id",
            postgresql_where=text(_AVAILABLE),
        ),
        Index("ix_listings_seller_user_id_created_at", "seller_user_id", "created_at"),
        Index("ix_listings_product_id", "product_id"),
        Index(
            "uq_listings_source_license_id_active",
            "source_license_id",
            unique=True,
            postgresql_where=text(_ACTIVE_FOR_LICENCE),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id")
    )
    listing_type: Mapped[str] = mapped_column(String(16))
    source_license_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    licence_type_code: Mapped[str] = mapped_column(String(32))
    licence_type_policy_version: Mapped[int] = mapped_column(Integer)
    display_title: Mapped[str | None] = mapped_column(String(DISPLAY_TITLE_MAX))
    display_description: Mapped[str | None] = mapped_column(Text)
    price_paise: Mapped[int] = mapped_column(BigInteger)
    price_policy_version: Mapped[int] = mapped_column(Integer)
    max_allowed_price_paise_at_publish: Mapped[int | None] = mapped_column(BigInteger)
    capacity_model_snapshot: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(32), server_default="DRAFT")
    hold_buyer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    hold_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    hold_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The P6 sale order (the foreign key to core.orders is added in P6).
    sale_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id", use_alter=True)
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # D-155: when the current time for sale began (publication, then each released hold).
    for_sale_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ListingStatusEvent(Base):
    """Append-only history of every listing transition (D-049 item 4)."""

    __tablename__ = "listing_status_events"
    __table_args__ = (
        CheckConstraint(_in("to_status", LISTING_STATUSES), name="to_status"),
        Index("ix_listing_status_events_listing_id", "listing_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    hold_reference: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ListingControlResult(Base):
    """Append-only control results; the latest per control counts (D-049 item 9)."""

    __tablename__ = "listing_control_results"
    __table_args__ = (
        CheckConstraint(_in("result", CONTROL_RESULTS), name="result"),
        CheckConstraint("control_code ~ '^[A-Z][A-Z0-9_]{2,39}$'", name="control_code_format"),
        Index("ix_listing_control_results_listing_id_code", "listing_id", "control_code", "id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    control_code: Mapped[str] = mapped_column(String(40))
    result: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(32))
    detail_code: Mapped[str | None] = mapped_column(String(64))
    recorded_by: Mapped[str] = mapped_column(String(64))
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ListingRateOverflow(Base):
    """D-156: a seller hit the hourly listing limit in this hour; the order-jobs worker opens a
    review case from it (unless the Super Admin already let this account off)."""

    __tablename__ = "listing_rate_overflows"
    __table_args__ = (UniqueConstraint("user_id", "window_start"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
