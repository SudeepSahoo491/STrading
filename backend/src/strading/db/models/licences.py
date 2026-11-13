"""Platform licences: the read model of the RESALE rights gate (PDF §6; D-049 item 7).

Built in P5 so the resale authorization check reads authoritative licence data. **Nothing in
P5 writes these tables**: the P6 finalization transaction creates purchase-derived licences
and transfers (and gets the writer grants then). A licence is never rewritten: a transfer
creates a new row, and status changes are recorded in ``license_status_events`` (§6).

The permission columns are a snapshot of the licence-type policy at issuance (D-050, D-051),
so a later policy change never changes an existing licence.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

LICENCE_STATUSES = ("ACTIVE", "TRANSFERRED", "REVOKED", "SUSPENDED", "EXPIRED")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class License(Base):
    __tablename__ = "licenses"
    __table_args__ = (
        CheckConstraint(_in("status", LICENCE_STATUSES), name="status"),
        CheckConstraint("licence_type_policy_version >= 1", name="policy_version_positive"),
        CheckConstraint("licence_version >= 1", name="licence_version_positive"),
        CheckConstraint("NOT resale_allowed OR transfer_allowed", name="resale_needs_transfer"),
        CheckConstraint(
            "product_file_hash IS NULL OR product_file_hash ~ '^[0-9a-f]{64}$'",
            name="product_file_hash_format",
        ),
        CheckConstraint(
            "licence_hash IS NULL OR licence_hash ~ '^[0-9a-f]{64}$'", name="licence_hash_format"
        ),
        CheckConstraint(
            "parent_license_id IS NULL OR parent_license_id <> id", name="not_own_parent"
        ),
        Index("ix_licenses_grantee_user_id_status", "grantee_user_id", "status"),
        Index("ix_licenses_product_id", "product_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id")
    )
    grantor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    grantee_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    # The purchase order (foreign key added by migration 0008, P6).
    original_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id", use_alter=True), unique=True
    )
    licence_type_code: Mapped[str] = mapped_column(String(32))
    licence_type_policy_version: Mapped[int] = mapped_column(Integer)
    permitted_actions: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    resale_allowed: Mapped[bool] = mapped_column(Boolean)
    transfer_allowed: Mapped[bool] = mapped_column(Boolean)
    derivative_creation_allowed: Mapped[bool] = mapped_column(Boolean)
    derivative_resale_allowed: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String(16), server_default="ACTIVE")
    product_file_hash: Mapped[str | None] = mapped_column(String(64))
    licence_version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    platform_terms_version: Mapped[str | None] = mapped_column(String(32))
    licence_hash: Mapped[str | None] = mapped_column(String(64))
    parent_license_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LicenseStatusEvent(Base):
    """Append-only history of licence status changes (written by P6 onwards)."""

    __tablename__ = "license_status_events"
    __table_args__ = (
        CheckConstraint(_in("to_status", LICENCE_STATUSES), name="to_status"),
        Index("ix_license_status_events_license_id", "license_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LicenceTransferEvent(Base):
    """The §6 transfer chain: old holder → new licence for the new buyer (written by P6)."""

    __tablename__ = "licence_transfer_events"
    __table_args__ = (
        CheckConstraint(_in("status", ("COMPLETED", "REVERSED")), name="status"),
        CheckConstraint("from_license_id <> to_license_id", name="distinct_licences"),
        Index("ix_licence_transfer_events_from_license_id", "from_license_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    from_license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id")
    )
    to_license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id"), unique=True
    )
    previous_holder_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    new_holder_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    transaction_ref: Mapped[str | None] = mapped_column(String(64))
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id")
    )
    licence_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
