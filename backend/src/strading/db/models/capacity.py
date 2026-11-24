"""The resale-capacity ledger (PDF §12, §52, §54, §78, §79; D-015, D-049).

An internal pricing entitlement, **never** a wallet, cash or asset balance (§12, §79). Every
table is append-only (GRANTs + ``append_only_guard`` triggers, migration 0007):

* a **lot** is created once per eligible completed purchase, only by the P6 finalization
  transaction (D-049 item 13), and never changes;
* a **reservation** holds capacity for a published listing; its end is a separate
  **closure** row (``CONSUMED`` or ``RELEASED``), unique per reservation;
* a **consumption** records which lot paid for a sale, allocated FIFO (§12);
* an **adjustment** is a staff correction (P10), positive or negative. A deduction may leave
  the user's total at zero or **below**: the deficit is never clamped and is offset by later
  eligible purchases (owner, D-054). A credit not tied to a lot is consumable like a lot.

Remaining capacity is derived (``ledger.resale_capacity_lot_balances``), never stored or
rewritten (§54: "Never silently rewrite remaining capacity").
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

CAPACITY_MODELS = ("ITEM_BOUND", "POOLED")


class CapacityLot(Base):
    __tablename__ = "resale_capacity_lots"
    __table_args__ = (
        CheckConstraint("principal_value_paise > 0", name="principal_positive"),
        CheckConstraint("reward_value_paise >= 0", name="reward_not_negative"),
        CheckConstraint(
            "total_capacity_paise = principal_value_paise + reward_value_paise",
            name="total_is_sum",
        ),
        Index("ix_resale_capacity_lots_user_fifo", "user_id", "created_at", "id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    # The purchase order (the foreign key to core.orders is added in P6).
    source_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    source_license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.licenses.id"), unique=True
    )
    principal_value_paise: Mapped[int] = mapped_column(BigInteger)
    reward_value_paise: Mapped[int] = mapped_column(BigInteger)
    total_capacity_paise: Mapped[int] = mapped_column(BigInteger)
    reward_policy_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CapacityReservation(Base):
    __tablename__ = "resale_capacity_reservations"
    __table_args__ = (
        CheckConstraint(
            f"capacity_model IN ({', '.join(repr(m) for m in CAPACITY_MODELS)})",
            name="capacity_model",
        ),
        CheckConstraint("reserved_paise > 0", name="reserved_positive"),
        CheckConstraint(
            "(capacity_model = 'ITEM_BOUND') = (lot_id IS NOT NULL)", name="item_bound_has_lot"
        ),
        Index("ix_resale_capacity_reservations_user_id", "user_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id"), unique=True
    )
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.resale_capacity_lots.id")
    )
    capacity_model: Mapped[str] = mapped_column(String(16))
    reserved_paise: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CapacityReservationClosure(Base):
    __tablename__ = "resale_capacity_reservation_closures"
    __table_args__ = (
        CheckConstraint("kind IN ('CONSUMED', 'RELEASED')", name="kind"),
        CheckConstraint(
            "kind <> 'CONSUMED' OR sale_order_id IS NOT NULL", name="consumed_has_order"
        ),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "ledger.resale_capacity_reservations.id",
            name="fk_resale_capacity_reservation_closures_reservation",
        ),
        unique=True,
    )
    kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(64))
    sale_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CapacityConsumption(Base):
    __tablename__ = "resale_capacity_consumptions"
    __table_args__ = (
        CheckConstraint("consumed_amount_paise > 0", name="amount_positive"),
        UniqueConstraint(
            "sale_order_id", "lot_id", name="uq_resale_capacity_consumptions_sale_order_lot"
        ),
        Index("ix_resale_capacity_consumptions_lot_id", "lot_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    sale_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    # NULL: drawn from the user's admin credit that is not tied to a lot (D-054).
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.resale_capacity_lots.id")
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "ledger.resale_capacity_reservations.id",
            name="fk_resale_capacity_consumptions_reservation",
        ),
    )
    consumed_amount_paise: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CapacityAdjustment(Base):
    """A staff correction (§35, §37; D-039; written by the admin API, P10) or an automatic
    system deduction with its source (D-054), recorded once per source."""

    __tablename__ = "resale_capacity_adjustments"
    __table_args__ = (
        CheckConstraint("amount_paise <> 0", name="amount_not_zero"),
        CheckConstraint("adjustment_kind IN ('DELTA', 'SET_TO_TARGET')", name="kind"),
        CheckConstraint("char_length(btrim(reason)) BETWEEN 1 AND 2000", name="reason_present"),
        # D-153: SUPER_ADMIN's optional message for the user, shown in the Balance Record.
        CheckConstraint(
            "user_note IS NULL OR length(btrim(user_note)) BETWEEN 1 AND 500",
            name="user_note_length",
        ),
        CheckConstraint("actor_type IN ('ADMIN', 'SYSTEM')", name="actor_type"),
        CheckConstraint(
            "(actor_type = 'ADMIN') = (admin_id IS NOT NULL)", name="admin_iff_admin_actor"
        ),
        CheckConstraint(
            "actor_type <> 'SYSTEM' OR (source_type IS NOT NULL AND source_ref IS NOT NULL)",
            name="system_has_source",
        ),
        CheckConstraint(
            "source_type IS NULL OR source_type IN ('SELLER_OVERPAYMENT')", name="source_type"
        ),
        Index(
            "uq_resale_capacity_adjustments_source",
            "source_type",
            "source_ref",
            unique=True,
            postgresql_where=text("source_type IS NOT NULL"),
        ),
        Index("ix_resale_capacity_adjustments_user_id", "user_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    lot_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.resale_capacity_lots.id")
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    adjustment_kind: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    user_note: Mapped[str | None] = mapped_column(Text)  # D-153
    actor_type: Mapped[str] = mapped_column(String(16), server_default="ADMIN")
    admin_id: Mapped[str | None] = mapped_column(String(32))
    source_type: Mapped[str | None] = mapped_column(String(32))
    source_ref: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    old_derived_paise: Mapped[int | None] = mapped_column(BigInteger)
    new_derived_paise: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
