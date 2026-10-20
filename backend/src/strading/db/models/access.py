"""Short-lived access authorizations for Owned Things content and licence certificates (PDF §30,
§45; owner decisions D-071, D-072; engineering specifics D-074). Built by migration
``0009_referrals_promotions_access``.

Every row is append-only and bound to the caller's user **and** backend session (no device
binding, D-065/D-071). A database guard refuses a grant for another user's session, a revoked
session, a licence the caller does not hold, an inactive owned item or licence, or a lifetime
over 15 minutes. Serving content or a certificate re-checks the same state on every request.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

ACCESS_EVENTS = (
    "OPEN_SESSION_ISSUED",
    "OPEN_DENIED",
    "CONTENT_SERVED",
    "SYNC",
    # D-099 (migration 0015): the device delivery of a purchased file.
    "DELIVERY_CONFIRMED",
    "DELIVERY_REJECTED",
    "REDELIVERY_DENIED",
)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentSession(Base):
    __tablename__ = "content_sessions"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        Index("ix_content_sessions_user_id_created_at", "user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    owned_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.owned_items.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    user_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_sessions.id")
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class OwnedItemAccessEvent(Base):
    __tablename__ = "owned_item_access_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('OPEN_SESSION_ISSUED', 'OPEN_DENIED', 'CONTENT_SERVED', 'SYNC', "
            "'DELIVERY_CONFIRMED', 'DELIVERY_REJECTED', 'REDELIVERY_DENIED')",
            name="event_type",
        ),
        Index(
            "ix_owned_item_access_events_owned_item_id_created_at", "owned_item_id", "created_at"
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owned_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.owned_items.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    user_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_sessions.id")
    )
    content_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.content_sessions.id")
    )
    event_type: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class CertificateAccessGrant(Base):
    __tablename__ = "certificate_access_grants"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        Index("ix_certificate_access_grants_user_id_created_at", "user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    user_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_sessions.id")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class OwnedItemDelivery(Base):
    """D-099 (migration 0015): one confirmed device delivery of one original file to the buyer's
    app. Append-only; written only after the app has received the whole file, verified it
    against the recorded SHA-256 and committed it to its encrypted store. An owned item is
    delivered when every clean original file of its version has a row."""

    __tablename__ = "owned_item_deliveries"
    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        Index(
            "uq_owned_item_deliveries_owned_item_id_product_file_id",
            "owned_item_id",
            "product_file_id",
            unique=True,
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owned_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.owned_items.id")
    )
    product_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_files.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    user_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_sessions.id")
    )
    content_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.content_sessions.id")
    )
    sha256: Mapped[str] = mapped_column(String(64))
    confirmed_at: Mapped[datetime] = _now()


RETENTION_EVENTS = ("DELETED", "DELETE_FAILED")


class ProductFileRetentionEvent(Base):
    """D-099 (migration 0015): what happened to the server copy of a product's original file.
    Append-only: a failed attempt and the final deletion are each one row; there is at most one
    ``DELETED`` row per file, and a database guard refuses any event for a preview. Absent any
    row the copy is retained. The product file row itself never changes."""

    __tablename__ = "product_file_retention_events"
    __table_args__ = (
        CheckConstraint("event_type IN ('DELETED', 'DELETE_FAILED')", name="event_type"),
        CheckConstraint("attempt_no >= 1", name="attempt_positive"),
        CheckConstraint(
            "(event_type = 'DELETE_FAILED') = (error IS NOT NULL)", name="failure_has_error"
        ),
        Index(
            "uq_product_file_retention_events_deleted",
            "product_file_id",
            unique=True,
            postgresql_where=text("event_type = 'DELETED'"),
        ),
        Index(
            "ix_product_file_retention_events_product_file_id_created_at",
            "product_file_id",
            "created_at",
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_files.id")
    )
    event_type: Mapped[str] = mapped_column(String(16))
    attempt_no: Mapped[int] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
