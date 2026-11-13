"""Reward overrides, the reward ledger and seller settlements (PDF §9, §10, §18, §53, §88;
owner decisions D-037, D-040, D-053, D-057, D-061, D-062 item 1).

* **Reward ledger.** Append-only. The buyer's purchase reward and the seller's ₹5
  (``SELLER_EVIDENCE_REWARD``) are written **only** inside the §56 finalization transaction
  (D-037), once per order (a partial unique index), with the reward policy version, rate,
  fixed part and rounding rule of the order's snapshot. 1 point = ₹1, stored in paise (D-040).
  Balances are derived (``ledger.reward_balances``), never stored.
* **Reward overrides (§10).** Append-only; P6 only reads them when an order snapshots its
  reward configuration. Who may create one is decided with the admin API (C-004, P10).
* **Settlements (D-061).** One provisional record per order from creation, with the D-057
  amounts (gross = order amount, platform fee ₹0, system/payment charge ₹0, net = gross) that
  never change. Only the status changes, every change in ``settlement_events``; a trigger
  keeps a frozen settlement frozen until a staff decision and completes it only after
  ``VERIFIED``.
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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base
from strading.db.ledger import LedgerEntryMixin

REWARD_SOURCES = ("ORDER_PURCHASE", "SELLER_EVIDENCE", "ADJUSTMENT", "REVERSAL")
REWARD_ENTRY_TYPES = ("PURCHASE_REWARD", "SELLER_EVIDENCE_REWARD", "ADJUSTMENT", "REVERSAL")
SETTLEMENT_STATUSES = (
    "PENDING_BUYER_EVIDENCE",
    "PENDING_SELLER_EVIDENCE",
    "VERIFYING",
    "VERIFIED",
    "REJECTED",
    "UNDER_REVIEW",
    "FROZEN",
    "COMPLETED",
    "REVERSED",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class RewardOverride(Base):
    __tablename__ = "reward_overrides"
    __table_args__ = (
        CheckConstraint(
            "(target_product_id IS NULL) <> (target_listing_id IS NULL)", name="one_target"
        ),
        Index("ix_reward_overrides_target_listing_id", "target_listing_id"),
        Index("ix_reward_overrides_target_product_id", "target_product_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    # P10 (migration 0014): set on every override created through the admin API.
    public_id: Mapped[str | None] = mapped_column(String(16), unique=True)
    default_rate_bps: Mapped[int] = mapped_column(Integer)
    override_rate_bps: Mapped[int] = mapped_column(Integer)
    fixed_component_paise: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(Text)
    admin_id: Mapped[str] = mapped_column(String(32))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    target_product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    target_listing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    revokes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.reward_overrides.id")
    )
    created_at: Mapped[datetime] = _now()


class RewardLedgerEntry(LedgerEntryMixin, Base):
    __tablename__ = "reward_ledger"
    __table_args__ = (
        CheckConstraint(_in("source_type", REWARD_SOURCES), name="source_type"),
        CheckConstraint(_in("entry_type", REWARD_ENTRY_TYPES), name="entry_type"),
        CheckConstraint("status IN ('CONFIRMED', 'PENDING')", name="status"),
        CheckConstraint("amount_paise <> 0", name="amount_not_zero"),
        Index(
            "uq_reward_ledger_source_order_entry",
            "source_order_id",
            "entry_type",
            unique=True,
            postgresql_where=text("reversal_of IS NULL AND source_order_id IS NOT NULL"),
        ),
        Index("ix_reward_ledger_user_id_created_at", "user_id", "created_at"),
        {"schema": "ledger"},
    )

    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    source_type: Mapped[str] = mapped_column(String(24))
    source_order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    entry_type: Mapped[str] = mapped_column(String(32))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="CONFIRMED")
    reward_policy_version: Mapped[int | None] = mapped_column(Integer)
    rate_bps: Mapped[int | None] = mapped_column(Integer)
    fixed_paise: Mapped[int | None] = mapped_column(BigInteger)
    base_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    rounding: Mapped[str | None] = mapped_column(String(16))


class Settlement(Base):
    __tablename__ = "settlements"
    __table_args__ = (
        CheckConstraint(_in("status", SETTLEMENT_STATUSES), name="status"),
        CheckConstraint(
            "gross_entitlement_paise > 0 AND platform_fee_paise >= 0 "
            "AND system_payment_charge_paise >= 0 AND net_entitlement_paise = "
            "gross_entitlement_paise - platform_fee_paise - system_payment_charge_paise",
            name="amounts",
        ),
        Index("ix_settlements_seller_user_id_status", "seller_user_id", "status"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    currency: Mapped[str] = mapped_column(String(3), server_default="INR")
    gross_entitlement_paise: Mapped[int] = mapped_column(BigInteger)
    platform_fee_paise: Mapped[int] = mapped_column(BigInteger)
    system_payment_charge_paise: Mapped[int] = mapped_column(BigInteger)
    net_entitlement_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(24), server_default="PENDING_BUYER_EVIDENCE")
    fee_policy_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class SettlementEvent(Base):
    __tablename__ = "settlement_events"
    __table_args__ = (
        CheckConstraint(_in("to_status", SETTLEMENT_STATUSES), name="to_status"),
        Index("ix_settlement_events_settlement_id_created_at", "settlement_id", "created_at"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    settlement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.settlements.id")
    )
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _now()
