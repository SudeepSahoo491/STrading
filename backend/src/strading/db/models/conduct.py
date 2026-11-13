"""Conduct, accountability and risk records (PDF §0A, §11, §18, §21A, §33, §40–§43, §75; owner
decisions D-076; engineering specifics D-077). Built by migration ``0010_behaviour_fraud_controls``.

* ``UserStatusEvent`` (append-only): every account status change. ``users.status`` changes only
  through ``core.change_user_status``, which writes the event in the same statement.
* ``AccountRestriction``: why an account is restricted, linked to its case; lifted, never
  edited or deleted. At most one active restriction per source.
* ``BehaviourAccount``: the score projection, hard bounds 4.0–10.0, moved only by the behaviour
  event chain (a database guard).
* ``CaseHelpRequest`` (append-only): the restricted user asked for help on their open case.
* ``ReferralAccountabilityCase`` and ``ReferralAccountabilityCaseItem`` (items append-only).
* ``FalseUtrIncident`` (append-only, numbered per buyer) and ``AccountPenaltyEntry``
  (append-only, signed) with the ``ledger.account_penalty_balances`` view.
* ``RiskReviewCase``, ``ListingRiskAssessment`` (append-only), ``ContentReport``,
  ``SessionSecurityEvent`` (append-only) and ``BlockedPhone``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

RESTRICTION_SOURCES = ("BEHAVIOUR_FLOOR", "REFERRAL_ACCOUNTABILITY", "ADMIN_DECISION")
ACCOUNTABILITY_RULES = ("TEN_DISTINCT_RESTRICTED", "FIRST_FOUR_RESTRICTED")
REVIEW_OPEN = ("OPEN", "UNDER_REVIEW", "ACTION_REQUIRED")
REVIEW_CLOSED = ("RESOLVED", "REJECTED")
REPORT_CATEGORIES = (
    "UNUSUALLY_HIGH_PRICE",
    "MISLEADING_PRODUCT",
    "POOR_QUALITY",
    "STOLEN_CONTENT",
    "COPYRIGHT_INFRINGEMENT",
    "UNAUTHORIZED_RESALE",
    "FAKE_OWNERSHIP",
    "PIRACY",
    "PROHIBITED_CONTENT",
    "ILLEGAL_CONTENT",
    "DUPLICATE_PRODUCT",
    "FRAUD",
    "OTHER",
)
_OPEN_SQL = "status IN ('OPEN', 'UNDER_REVIEW', 'ACTION_REQUIRED')"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _actor() -> tuple[Mapped[str], Mapped[str]]:
    return mapped_column(String(16)), mapped_column(String(64))


# ---- status and restrictions ------------------------------------------------------------------
class UserStatusEvent(Base):
    __tablename__ = "user_status_events"
    __table_args__ = (
        CheckConstraint("from_status <> to_status", name="changes"),
        Index("ix_user_status_events_user_id_created_at", "user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    reason_code: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text)
    case_ref: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class AccountRestriction(Base):
    __tablename__ = "account_restrictions"
    __table_args__ = (
        Index(
            "uq_account_restrictions_user_id_source_active",
            "user_id",
            "source",
            unique=True,
            postgresql_where=text("lifted_at IS NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    source: Mapped[str] = mapped_column(String(32))
    case_type: Mapped[str | None] = mapped_column(String(32))
    case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifted_by: Mapped[str | None] = mapped_column(String(64))
    lift_reason: Mapped[str | None] = mapped_column(Text)


# ---- behaviour -----------------------------------------------------------------------------------
class BehaviourAccount(Base):
    __tablename__ = "behaviour_accounts"
    __table_args__ = (
        CheckConstraint("points_tenths BETWEEN 40 AND 100", name="bounds"),
        {"schema": "ledger"},
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id"), primary_key=True
    )
    points_tenths: Mapped[int] = mapped_column(Integer, server_default="100")
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class CaseHelpRequest(Base):
    __tablename__ = "case_help_requests"
    __table_args__ = (UniqueConstraint("case_type", "case_id"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    case_type: Mapped[str] = mapped_column(String(32))
    case_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _now()


# ---- referral accountability -------------------------------------------------------------------
class ReferralAccountabilityCase(Base):
    __tablename__ = "referral_accountability_cases"
    __table_args__ = (UniqueConstraint("referrer_user_id", "rule_code"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    referrer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    rule_code: Mapped[str] = mapped_column(String(40))
    qualifying_count: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    decision: Mapped[str | None] = mapped_column(String(32))
    unblock_link: Mapped[bool | None] = mapped_column(Boolean)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class ReferralAccountabilityCaseItem(Base):
    __tablename__ = "referral_accountability_case_items"
    __table_args__ = (UniqueConstraint("case_id", "referral_id"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.referral_accountability_cases.id")
    )
    referral_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.referrals.id")
    )
    referred_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    status_event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_status_events.id")
    )
    qualifying_count_at_time: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _now()


# ---- false UTR and penalties ---------------------------------------------------------------------
class FalseUtrIncident(Base):
    __tablename__ = "false_utr_incidents"
    __table_args__ = (UniqueConstraint("user_id", "incident_no"), {"schema": "core"})

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    review_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.payment_review_cases.id")
    )
    incident_no: Mapped[int] = mapped_column(Integer)
    attempted_amount_paise: Mapped[int] = mapped_column(BigInteger)
    marked_by: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class AccountPenaltyEntry(Base):
    __tablename__ = "account_penalty_entries"
    __table_args__ = (
        Index("ix_account_penalty_entries_user_id_created_at", "user_id", "created_at"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    entry_type: Mapped[str] = mapped_column(String(24))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.false_utr_incidents.id"), unique=True
    )
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.account_penalty_entries.id"), unique=True
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.risk_review_cases.id")
    )
    basis_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


# A read-only view (not created by the ORM).
penalty_balances = Table(
    "account_penalty_balances",
    MetaData(),
    Column("user_id", UUID(as_uuid=True)),
    Column("balance", BigInteger),
    Column("entry_count", BigInteger),
    schema="ledger",
)


# ---- risk, listing checks and reports ------------------------------------------------------------
class RiskReviewCase(Base):
    __tablename__ = "risk_review_cases"
    __table_args__ = (
        Index(
            "uq_risk_review_cases_subject_open",
            "subject_type",
            "subject_id",
            "reason_code",
            unique=True,
            postgresql_where=text(_OPEN_SQL),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    subject_type: Mapped[str] = mapped_column(String(16))
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    reason_code: Mapped[str] = mapped_column(String(40))
    risk_class: Mapped[str | None] = mapped_column(String(8))
    blocking: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    decision: Mapped[str | None] = mapped_column(String(32))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(32))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class ListingRiskAssessment(Base):
    __tablename__ = "listing_risk_assessments"
    __table_args__ = (
        Index("ix_listing_risk_assessments_listing_id", "listing_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    product_type: Mapped[str] = mapped_column(String(32))
    price_paise: Mapped[int] = mapped_column(BigInteger)
    price_anomaly: Mapped[str] = mapped_column(String(24))
    sample_size: Mapped[int] = mapped_column(Integer)
    robust_z_x100: Mapped[int | None] = mapped_column(Integer)
    price_jump: Mapped[str] = mapped_column(String(24))
    jump_ratio_bps: Mapped[int | None] = mapped_column(Integer)
    signal_class: Mapped[str] = mapped_column(String(8))
    classification: Mapped[str] = mapped_column(String(8))
    components: Mapped[dict[str, Any]] = mapped_column(JSONB)
    policy_version: Mapped[int] = mapped_column(Integer)
    review_case_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.risk_review_cases.id")
    )
    created_at: Mapped[datetime] = _now()


class ContentReport(Base):
    __tablename__ = "content_reports"
    __table_args__ = (
        Index(
            "uq_content_reports_reporter_product_open",
            "reporter_user_id",
            "product_id",
            unique=True,
            postgresql_where=text(_OPEN_SQL),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    listing_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.listings.id")
    )
    reporter_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    category: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    review_case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.risk_review_cases.id")
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


# ---- sessions and phones -------------------------------------------------------------------------
class SessionSecurityEvent(Base):
    __tablename__ = "session_security_events"
    __table_args__ = (
        Index("ix_session_security_events_session_id", "session_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.user_sessions.id")
    )
    event_type: Mapped[str] = mapped_column(String(32))
    from_network: Mapped[str | None] = mapped_column(String(64))
    to_network: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()


class BlockedPhone(Base):
    __tablename__ = "blocked_phones"
    __table_args__ = (
        Index(
            "uq_blocked_phones_phone_lookup_hash_active",
            "phone_lookup_hash",
            unique=True,
            postgresql_where=text("lifted_at IS NULL"),
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    phone_lookup_hash: Mapped[bytes] = mapped_column(LargeBinary)
    reason: Mapped[str] = mapped_column(Text)
    blocked_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifted_by: Mapped[str | None] = mapped_column(String(64))
    lift_reason: Mapped[str | None] = mapped_column(Text)
