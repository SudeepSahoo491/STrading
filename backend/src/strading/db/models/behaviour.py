"""Behaviour events, the red-flag intervention case and anti-collusion signals (PDF §0A,
§17, §21A, §40–§42; owner decisions D-056, D-060, D-062 items 5 and 6).

* ``behaviour_events`` (append-only) record every seller-evidence timer step with the points
  before, the change and the points after, in integer tenths (D-007). A step is recorded once
  per order, rule and step (``UNIQUE``), so a retried timer never deducts twice. Points never
  go below the floor of 4 (D-062 item 5); later steps are still recorded, taking nothing.
* ``admin_intervention_cases``: reaching 4 red-flags the account (one open case per user).
* ``fraud_signals`` (append-only, internal): signal → risk flag → investigation. A signal
  never labels a user fraudulent and is never shown to consumers (§40, §41).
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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

# P8 (D-076): no permanent restriction; an admin restores points or keeps the restriction.
INTERVENTION_DECISIONS = (
    "WARN",
    "FREEZE_TRANSACTIONS",
    "FREEZE_ACCOUNT",
    "BLOCK",
    "NO_ACTION",
    "RESTORE_POINTS",
    "KEEP_RESTRICTED",
)
SEVERITIES = ("LOW", "MEDIUM", "HIGH")


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class BehaviourEvent(Base):
    __tablename__ = "behaviour_events"
    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "rule_code",
            "step_no",
            name="uq_behaviour_events_order_id_rule_code_step_no",
        ),
        CheckConstraint(
            "points_after_tenths = points_before_tenths + points_change_tenths "
            "AND points_after_tenths >= 0",
            name="arithmetic",
        ),
        Index("ix_behaviour_events_user_id_created_at", "user_id", "created_at", "id"),
        # P8: an admin restoration is recorded once per intervention case.
        Index(
            "uq_behaviour_events_case_ref_admin_restore",
            "case_ref",
            unique=True,
            postgresql_where=text("rule_code = 'ADMIN_RESTORE'"),
        ),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    rule_code: Mapped[str] = mapped_column(String(40))
    step_no: Mapped[int] = mapped_column(Integer)
    points_before_tenths: Mapped[int] = mapped_column(Integer)
    points_change_tenths: Mapped[int] = mapped_column(Integer)
    points_after_tenths: Mapped[int] = mapped_column(Integer)
    floor_applied: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    case_ref: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _now()


class AdminInterventionCase(Base):
    __tablename__ = "admin_intervention_cases"
    __table_args__ = (
        CheckConstraint("status IN ('OPEN', 'DECIDED')", name="status"),
        Index(
            "uq_admin_intervention_cases_user_id_open",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'OPEN'"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    trigger_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.behaviour_events.id")
    )
    points_at_trigger_tenths: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    decision: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class FraudSignal(Base):
    __tablename__ = "fraud_signals"
    __table_args__ = (
        CheckConstraint("severity IN ('LOW', 'MEDIUM', 'HIGH')", name="severity"),
        CheckConstraint("score BETWEEN 0 AND 100", name="score"),
        Index(
            "uq_fraud_signals_order_id_signal_code",
            "order_id",
            "signal_code",
            unique=True,
            postgresql_where=text("order_id IS NOT NULL"),
        ),
        Index("ix_fraud_signals_user_id_created_at", "user_id", "created_at"),
        # P8: signals that are not tied to one order are de-duplicated by key.
        Index(
            "uq_fraud_signals_dedupe_key",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    related_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    signal_code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(8))
    blocking: Mapped[bool] = mapped_column(Boolean)
    score: Mapped[int] = mapped_column(SmallInteger)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()
    listing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
