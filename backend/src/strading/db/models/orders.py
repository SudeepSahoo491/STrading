"""Payment destinations, orders and their immutable payment instructions (PDF §13, §14, §17,
§18, §88; owner decisions D-055, D-056, D-059 and D-062).

* **Destinations (D-062 item 2).** No approval system: a seller saves bank, UPI or QR details
  (at most 5 kept, §13), encrypted with the payment-data key and masked on read. Payment
  fields never change (a correction is a new destination); a paused destination
  (``UNAVAILABLE``, 3 distinct buyers within 1 hour, D-062 item 3) is skipped for new orders.
* **Orders (D-055).** The stored states are exactly the D-055 set; ``VERIFIED`` appears only
  in the status history, inside the finalization transaction. A trigger in migration 0008
  enforces the transition table for every role, limits the consumer API role to cancelling a
  waiting order and marking evidence submitted, keeps order facts immutable and requires the
  verified payment row for ``COMPLETED``.
* **Instructions (§13, §88).** One immutable snapshot per order: a seller changing details
  later never alters a running order.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

ROUTES = ("BANK", "UPI", "QR")
DESTINATION_STATUSES = ("ACTIVE", "UNAVAILABLE", "REMOVED")
HEALTH_EVENTS = ("NOT_WORKING_REPORTED", "PAUSED", "REACTIVATED")
ORDER_STATUSES = (
    "AWAITING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE",
    "VERIFYING",
    "UNDER_REVIEW",
    "COMPLETED",
    "REJECTED",
    "EXPIRED",
    "CANCELLED",
    "FROZEN",
)
OPEN_ORDER_STATUSES = (
    "AWAITING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE",
    "VERIFYING",
    "UNDER_REVIEW",
    "FROZEN",
)
TERMINAL_ORDER_STATUSES = frozenset({"COMPLETED", "REJECTED", "EXPIRED", "CANCELLED"})
HISTORY_STATUSES = (*ORDER_STATUSES, "VERIFIED")
EVIDENCE_STATES = ("NONE", "SUBMITTED", "ACCEPTED", "REJECTED")
BUYER_CANCEL_REASONS = ("DESTINATION_NOT_WORKING", "CHANGED_MIND", "OTHER")
STAFF_CANCEL_REASONS = ("SELLER_EVIDENCE_MISSING", "STAFF_DECISION")
CANCEL_REASONS = (*BUYER_CANCEL_REASONS, *STAFF_CANCEL_REASONS)
STATEMENTS = ("PAYMENT_NOT_RECEIVED",)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class PayoutDestination(Base):
    __tablename__ = "payout_destinations"
    __table_args__ = (
        CheckConstraint(_in("type", ROUTES), name="type"),
        CheckConstraint(_in("status", DESTINATION_STATUSES), name="status"),
        CheckConstraint(
            "(destination_hash IS NULL) = (hmac_key_version IS NULL)", name="hash_has_version"
        ),
        Index("ix_payout_destinations_seller_user_id_status", "seller_user_id", "status"),
        Index("ix_payout_destinations_destination_hash", "destination_hash"),
        Index(
            "uq_payout_destinations_seller_hash_active",
            "seller_user_id",
            "destination_hash",
            unique=True,
            postgresql_where=text("status <> 'REMOVED' AND destination_hash IS NOT NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    type: Mapped[str] = mapped_column(String(8))
    beneficiary_name: Mapped[str | None] = mapped_column(String(100))
    account_number_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    account_last4: Mapped[str | None] = mapped_column(String(4))
    ifsc: Mapped[str | None] = mapped_column(String(11))
    upi_vpa_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    upi_vpa_masked: Mapped[str | None] = mapped_column(String(80))
    # D-155: the seller's own name for the destination ("PhonePe QR"); display text only.
    label: Mapped[str | None] = mapped_column(String(40))
    qr_upload_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id")
    )
    data_key_version: Mapped[int] = mapped_column(SmallInteger)
    destination_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    hmac_key_version: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="ACTIVE")
    status_changed_at: Mapped[datetime] = _now()
    # Start of the health-count window: reset by a re-activation (D-062 item 3).
    health_count_since: Mapped[datetime] = _now()
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(_in("status", ORDER_STATUSES), name="status"),
        CheckConstraint(
            "(status = 'FROZEN') = (frozen_from_status IS NOT NULL)", name="frozen_iff"
        ),
        CheckConstraint("buyer_user_id <> seller_user_id", name="buyer_not_seller"),
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        CheckConstraint("currency = 'INR'", name="currency"),
        CheckConstraint(_in("payment_route", ROUTES), name="payment_route"),
        CheckConstraint("lock_expires_at > locked_at", name="lock_after_creation"),
        Index(
            "uq_orders_listing_id_open",
            "listing_id",
            unique=True,
            postgresql_where=text(_in("status", OPEN_ORDER_STATUSES)),
        ),
        Index("ix_orders_buyer_user_id_created_at", "buyer_user_id", "created_at"),
        Index("ix_orders_seller_user_id_created_at", "seller_user_id", "created_at"),
        Index("ix_orders_status_lock_expires_at", "status", "lock_expires_at"),
        Index(
            "ix_orders_status_seller_evidence_clock_started_at",
            "status",
            "seller_evidence_clock_started_at",
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    buyer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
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
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), server_default="INR")
    payment_mode: Mapped[str] = mapped_column(String(24), server_default="MANUAL_EXTERNAL")
    payment_route: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(32), server_default="AWAITING_BUYER_EVIDENCE")
    frozen_from_status: Mapped[str | None] = mapped_column(String(32))
    buyer_evidence_status: Mapped[str] = mapped_column(String(16), server_default="NONE")
    seller_evidence_status: Mapped[str] = mapped_column(String(16), server_default="NONE")
    # The P5 listing hold token (D-052): releasing or completing the listing needs it.
    hold_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    licence_type_code: Mapped[str] = mapped_column(String(32))
    licence_type_policy_version: Mapped[int] = mapped_column(Integer)
    reward_config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reward_policy_version: Mapped[int] = mapped_column(Integer)
    purchase_reward_paise: Mapped[int] = mapped_column(BigInteger)
    seller_bonus_paise: Mapped[int] = mapped_column(BigInteger)
    order_policy_version: Mapped[int] = mapped_column(Integer)
    # Q-040 (D-067): in-flight actions use this consent version, never a later one.
    consent_policy_version: Mapped[int] = mapped_column(Integer)
    fee_policy_version: Mapped[int] = mapped_column(Integer)
    # P8 (D-076 item 4): the buyer's outstanding penalty when the order was created, set by the
    # database. It is shown with the order; it is never part of the seller's payment.
    outstanding_penalty_paise: Mapped[int] = mapped_column(BigInteger, server_default="0")
    locked_at: Mapped[datetime] = _now()
    lock_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    buyer_evidence_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    seller_evidence_clock_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    seller_evidence_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class ListingPaymentDestination(Base):
    """The seller's destinations offered on one listing, in order of preference."""

    __tablename__ = "listing_payment_destinations"
    __table_args__ = (
        CheckConstraint("position BETWEEN 1 AND 5", name="position"),
        UniqueConstraint(
            "listing_id", "position", name="uq_listing_payment_destinations_listing_id_position"
        ),
        Index("ix_listing_payment_destinations_destination_id", "destination_id"),
        {"schema": "core"},
    )

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id"), primary_key=True
    )
    destination_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "core.payout_destinations.id", name="fk_listing_payment_destinations_destination"
        ),
        primary_key=True,
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = _now()


class DestinationHealthEvent(Base):
    """Append-only: buyer reports that a destination is not working, pauses, re-activations."""

    __tablename__ = "destination_health_events"
    __table_args__ = (
        CheckConstraint(_in("event", HEALTH_EVENTS), name="event"),
        Index(
            "ix_destination_health_events_destination_id_created_at",
            "destination_id",
            "created_at",
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    destination_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("core.payout_destinations.id", name="fk_destination_health_events_destination"),
    )
    event: Mapped[str] = mapped_column(String(24))
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    reporter_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    __table_args__ = (
        CheckConstraint(_in("to_status", HISTORY_STATUSES), name="to_status"),
        Index("ix_order_status_history_order_id_created_at", "order_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class OrderCancellation(Base):
    """One per cancelled order. Only ``BUYER`` rows count toward the §17 limit (D-059)."""

    __tablename__ = "order_cancellations"
    __table_args__ = (
        CheckConstraint(_in("reason_code", CANCEL_REASONS), name="reason_code"),
        CheckConstraint("(actor_type = 'STAFF') = (staff_id IS NOT NULL)", name="staff_iff"),
        Index("ix_order_cancellations_buyer_user_id_created_at", "buyer_user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    buyer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    actor_type: Mapped[str] = mapped_column(String(8))
    staff_id: Mapped[str | None] = mapped_column(String(32))
    reason_code: Mapped[str] = mapped_column(String(32))
    reason_text: Mapped[str | None] = mapped_column(String(500))
    destination_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.payout_destinations.id")
    )
    created_at: Mapped[datetime] = _now()


class ManualPaymentInstruction(Base):
    """The exact instruction frozen for one order (§13, §88). Append-only."""

    __tablename__ = "manual_payment_instructions"
    __table_args__ = (
        CheckConstraint(_in("route", ROUTES), name="route"),
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    destination_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "core.payout_destinations.id", name="fk_manual_payment_instructions_destination"
        ),
    )
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    route: Mapped[str] = mapped_column(String(8))
    beneficiary_name: Mapped[str | None] = mapped_column(String(100))
    account_number_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    account_last4: Mapped[str | None] = mapped_column(String(4))
    ifsc: Mapped[str | None] = mapped_column(String(11))
    upi_vpa_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    upi_vpa_masked: Mapped[str | None] = mapped_column(String(80))
    qr_upload_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id")
    )
    data_key_version: Mapped[int] = mapped_column(SmallInteger)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    order_public_id: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class SellerPaymentStatement(Base):
    """A seller's "payment not received" statement: a review signal, never evidence (D-059 e)."""

    __tablename__ = "seller_payment_statements"
    __table_args__ = (
        CheckConstraint(_in("statement", STATEMENTS), name="statement"),
        Index("ix_seller_payment_statements_order_id", "order_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    statement: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _now()
