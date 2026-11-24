"""Refunds, holds, obligations and adjustments (PDF §35, §37, §38, §64; owner decisions D-078,
D-080; engineering specifics D-079, D-081). Built by migration
``0011_support_refunds_notices``.

* ``RefundCase`` (never deleted) and ``RefundCaseEvent`` (append-only): the manual,
  admin-controlled refund flow (owner, Q-014). STrading never moves money.
* ``SellerHold`` (ended once, never deleted): the seller-side amount held for a refund case.
* ``RefundEvidence`` (append-only): the seller's evidence that they refunded the buyer.
* ``RefundObligationEntry`` (append-only, signed) with the ``ledger.refund_obligation_balances``
  view: what a seller who did not refund owes; separate from every other ledger.
* ``Adjustment`` (append-only): the §37 record of each refund reversal and staff adjustment.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

REFUND_OPEN = ("INVESTIGATING", "AWAITING_SELLER_REFUND", "REFUND_VERIFIED", "SELLER_DEFAULTED")
REFUND_CLOSED = ("RESOLVED", "REJECTED")


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class RefundCase(Base):
    __tablename__ = "refund_cases"
    __table_args__ = (
        Index(
            "uq_refund_cases_order_open",
            "order_id",
            unique=True,
            postgresql_where=sql_text(
                "status IN ('INVESTIGATING', 'AWAITING_SELLER_REFUND', 'REFUND_VERIFIED', "
                "'SELLER_DEFAULTED')"
            ),
        ),
        Index("ix_refund_cases_buyer", "buyer_user_id"),
        Index("ix_refund_cases_seller", "seller_user_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    kind: Mapped[str] = mapped_column(String(16), server_default="REFUND")
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    buyer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.support_tickets.id")
    )
    status: Mapped[str] = mapped_column(String(24), server_default="INVESTIGATING")
    cap_paise: Mapped[int] = mapped_column(BigInteger)
    refund_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    opened_by: Mapped[str] = mapped_column(String(32))
    opened_reason: Mapped[str] = mapped_column(Text)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class RefundCaseEvent(Base):
    __tablename__ = "refund_case_events"
    __table_args__ = (
        Index("ix_refund_case_events_case", "refund_case_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    refund_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.refund_cases.id")
    )
    event_code: Mapped[str] = mapped_column(String(24))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    actor_type: Mapped[str] = mapped_column(String(8))
    actor_id: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=sql_text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()


class SellerHold(Base):
    __tablename__ = "seller_holds"
    __table_args__ = (
        Index(
            "uq_seller_holds_case_active",
            "refund_case_id",
            unique=True,
            postgresql_where=sql_text("status = 'ACTIVE'"),
        ),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    refund_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.refund_cases.id")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    seller_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    settlement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.settlements.id")
    )
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(8), server_default="ACTIVE")
    placed_by: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    ended_by: Mapped[str | None] = mapped_column(String(32))
    end_reason: Mapped[str | None] = mapped_column(Text)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class RefundEvidence(Base):
    __tablename__ = "refund_evidence"
    __table_args__ = ({"schema": "core"},)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    refund_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.refund_cases.id")
    )
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.orders.id"))
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    utr_reference: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class RefundObligationEntry(Base):
    __tablename__ = "refund_obligation_entries"
    __table_args__ = (
        Index(
            "uq_refund_obligation_entries_case",
            "refund_case_id",
            unique=True,
            postgresql_where=sql_text("entry_type = 'REFUND_OBLIGATION'"),
        ),
        Index("ix_refund_obligation_entries_user", "user_id", "created_at"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    entry_type: Mapped[str] = mapped_column(String(24))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    refund_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.refund_cases.id")
    )
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.refund_obligation_entries.id"), unique=True
    )
    actor_type: Mapped[str] = mapped_column(String(8), server_default="ADMIN")
    actor_id: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class Adjustment(Base):
    __tablename__ = "adjustments"
    __table_args__ = (
        Index(
            "uq_adjustments_refund_reversal",
            "refund_case_id",
            "adjustment_type",
            "user_id",
            unique=True,
            postgresql_where=sql_text("refund_case_id IS NOT NULL"),
        ),
        Index("ix_adjustments_user_id", "user_id", "created_at"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    adjustment_type: Mapped[str] = mapped_column(String(32))
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16), server_default="DELTA")
    refund_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.refund_cases.id")
    )
    case_ref: Mapped[str | None] = mapped_column(String(20))  # D-153: optional
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    target_table: Mapped[str | None] = mapped_column(String(64))
    target_ref: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    old_derived: Mapped[dict[str, Any]] = mapped_column(JSONB)
    new_derived: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text)
    staff_id: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
