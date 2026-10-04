"""Referrals and referral commissions (PDF §19–§22, §0A; owner decisions D-069, D-024 approved;
engineering specifics D-074). Built by migration ``0009_referrals_promotions_access``.

* **Referral codes.** One per user, ``REF-`` + 12 Crockford characters. ``referrals_recorded``
  is the per-referrer serial counter: recording a referral advances it by exactly one under the
  row lock, and the new value is the referral's ``sequence_no`` (PDF §0A "who is referred after
  whom"). Only an admin decision blocks a code (§0A, P10).
* **Attribution offers.** A referral preview (D-069) issues a single-use confirmation token
  bound to one sign-up ticket; registration must present it. The client never names a
  referrer itself.
* **Referrals.** Append-only and immutable: one referrer per user (``UNIQUE(referred)``), no
  self-referral (``CHECK``), written only in the transaction that creates the referred account
  (a database guard). Level B is derived by a query, never stored (§19).
* **Commissions.** Immutable facts, one per source order; the status is the append-only
  event history (``PENDING`` → ``CONFIRMED`` | ``CANCELLED``; ``CONFIRMED`` → ``REVERSED``),
  derived by ``ledger.referral_commission_statuses``. No commission row is ever changed.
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
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

CODE_PATTERN = "^REF-[0-9A-HJKMNP-TV-Z]{12}$"
CODE_STATUSES = ("ACTIVE", "BLOCKED")
COMMISSION_STATUSES = ("PENDING", "CONFIRMED", "CANCELLED", "REVERSED")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class ReferralCode(Base):
    __tablename__ = "referral_codes"
    __table_args__ = (
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        CheckConstraint(_in("status", CODE_STATUSES), name="status"),
        CheckConstraint("referrals_recorded >= 0", name="counter_not_negative"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id"), unique=True
    )
    code: Mapped[str] = mapped_column(String(16), unique=True)
    status: Mapped[str] = mapped_column(String(16), server_default="ACTIVE")
    referrals_recorded: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class ReferralAttributionOffer(Base):
    __tablename__ = "referral_attribution_offers"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        Index("ix_referral_attribution_offers_expires_at", "expires_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    signup_challenge_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.auth_challenges.id")
    )
    referral_code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.referral_codes.id")
    )
    offer_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class Referral(Base):
    __tablename__ = "referrals"
    __table_args__ = (
        CheckConstraint("referrer_user_id <> referred_user_id", name="no_self_referral"),
        CheckConstraint("sequence_no >= 1", name="sequence_positive"),
        CheckConstraint("attribution_source IN ('DEEP_LINK')", name="attribution_source"),
        UniqueConstraint("referrer_user_id", "sequence_no"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    referrer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    referred_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id"), unique=True
    )
    referral_code_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.referral_codes.id")
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    attribution_source: Mapped[str] = mapped_column(String(16))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class ReferralCommission(Base):
    __tablename__ = "referral_commissions"
    __table_args__ = (
        CheckConstraint("gross_transaction_value_paise > 0", name="gross_positive"),
        CheckConstraint("commission_rate_bps BETWEEN 1 AND 10000", name="rate_range"),
        CheckConstraint(
            "commission_amount_paise > 0 "
            "AND commission_amount_paise <= gross_transaction_value_paise",
            name="amount_range",
        ),
        CheckConstraint("commission_policy_version >= 1", name="policy_version_positive"),
        CheckConstraint("referrer_user_id <> referred_user_id", name="one_level"),
        Index(
            "ix_referral_commissions_referrer_user_id_created_at", "referrer_user_id", "created_at"
        ),
        Index("ix_referral_commissions_confirm_after", "confirm_after"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    referral_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.referrals.id")
    )
    referrer_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    referred_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    source_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id"), unique=True
    )
    gross_transaction_value_paise: Mapped[int] = mapped_column(BigInteger)
    commission_rate_bps: Mapped[int] = mapped_column(Integer)
    commission_amount_paise: Mapped[int] = mapped_column(BigInteger)
    commission_policy_version: Mapped[int] = mapped_column(Integer)
    confirm_after: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class ReferralCommissionEvent(Base):
    __tablename__ = "referral_commission_events"
    __table_args__ = (
        CheckConstraint(_in("to_status", COMMISSION_STATUSES), name="to_status"),
        UniqueConstraint("commission_id", "to_status"),
        Index(
            "uq_referral_commission_events_exit",
            "commission_id",
            unique=True,
            postgresql_where=text("to_status IN ('CONFIRMED', 'CANCELLED')"),
        ),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    commission_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.referral_commissions.id")
    )
    to_status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class ReferralMilestone(Base):
    """Owner D-080 item 8: a claimable box of resale-capacity credit (seeded, never changed)."""

    __tablename__ = "referral_milestones"
    __table_args__ = (
        CheckConstraint("required_referrals > 0", name="required"),
        CheckConstraint("amount_paise > 0", name="amount"),
        {"schema": "core"},
    )

    code: Mapped[str] = mapped_column(String(4), primary_key=True)
    required_referrals: Mapped[int] = mapped_column(Integer)
    amount_paise: Mapped[int] = mapped_column(BigInteger)


class ReferralMilestoneClaim(Base):
    """One claim per user and milestone (append-only), written by the trusted
    ``ledger.claim_referral_milestone`` function together with its capacity credit."""

    __tablename__ = "referral_milestone_claims"
    __table_args__ = (
        UniqueConstraint("user_id", "milestone_code"),
        CheckConstraint("amount_paise > 0", name="amount"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    milestone_code: Mapped[str] = mapped_column(
        String(4), ForeignKey("core.referral_milestones.code")
    )
    completed_referrals: Mapped[int] = mapped_column(Integer)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
