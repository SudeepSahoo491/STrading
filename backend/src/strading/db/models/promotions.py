"""The first-1000 promotional bonus (owner decisions D-070, D-073; engineering specifics D-074).
Built by migration ``0009_referrals_promotions_access``.

* **Campaign.** One row per promotion with its fixed terms and the atomic ``remaining_slots``
  counter: every grant decrements it by exactly one in the grant's own transaction, never below
  zero; at zero the campaign is ``CLOSED``. A database guard forbids any other change.
* **Eligibility.** Append-only: a new account accepted its last mandatory terms document
  (owner D-073). Recorded by the consumer API in that consent transaction; a database guard
  re-checks every mandatory consent of the recorded consent-policy version.
* **Grants and grant events.** Append-only. A grant is never updated or deleted; its usable
  contribution to resale capacity changes only through ``LOCKED``, ``UNLOCKED`` and ``REVOKED``
  events and their matching capacity entries (derived state: ``ledger.promotion_grant_states``).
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

GRANT_EVENTS = ("GRANTED", "LOCKED", "UNLOCKED", "REVOKED")


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class PromotionCampaign(Base):
    __tablename__ = "promotion_campaigns"
    __table_args__ = (
        CheckConstraint("code ~ '^[A-Z][A-Z0-9_]{2,31}$'", name="code_format"),
        CheckConstraint("total_slots > 0", name="slots"),
        CheckConstraint(
            "remaining_slots >= 0 AND remaining_slots <= total_slots", name="remaining_range"
        ),
        CheckConstraint(
            "min_amount_paise > 0 AND min_amount_paise <= max_amount_paise "
            "AND amount_step_paise > 0 AND min_amount_paise % amount_step_paise = 0 "
            "AND max_amount_paise % amount_step_paise = 0",
            name="amount_range",
        ),
        CheckConstraint("status IN ('OPEN', 'CLOSED')", name="status"),
        CheckConstraint("(status = 'CLOSED') = (remaining_slots = 0)", name="closed_iff_exhausted"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    total_slots: Mapped[int] = mapped_column(Integer)
    remaining_slots: Mapped[int] = mapped_column(Integer)
    min_amount_paise: Mapped[int] = mapped_column(BigInteger)
    max_amount_paise: Mapped[int] = mapped_column(BigInteger)
    amount_step_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), server_default="OPEN")
    starts_at: Mapped[datetime] = _now()
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class PromotionEligibility(Base):
    __tablename__ = "promotion_eligibility"
    __table_args__ = (
        CheckConstraint("consent_policy_version >= 1", name="policy_version_positive"),
        UniqueConstraint("campaign_id", "user_id"),
        Index("ix_promotion_eligibility_campaign_id_eligible_at", "campaign_id", "eligible_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.promotion_campaigns.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    consent_policy_version: Mapped[int] = mapped_column(Integer)
    eligible_at: Mapped[datetime] = _now()


class PromotionGrant(Base):
    __tablename__ = "promotion_grants"
    __table_args__ = (
        CheckConstraint("slot_no >= 1", name="slot_positive"),
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        UniqueConstraint("campaign_id", "user_id"),
        UniqueConstraint("campaign_id", "slot_no"),
        Index("ix_promotion_grants_user_id", "user_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.promotion_campaigns.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    slot_no: Mapped[int] = mapped_column(Integer)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    eligible_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


class PromotionGrantClaim(Base):
    """The user's claim of a grant (owner D-124; migration 0028). Append-only, one per grant;
    written only by ``ledger.claim_promotional_bonus`` with the capacity credit."""

    __tablename__ = "promotion_grant_claims"
    __table_args__ = (
        UniqueConstraint("public_id"),
        UniqueConstraint("grant_id"),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16))
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.promotion_grants.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    actor: Mapped[str] = mapped_column(String(64))
    claimed_at: Mapped[datetime] = _now()


class PromotionGrantEvent(Base):
    __tablename__ = "promotion_grant_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('GRANTED', 'LOCKED', 'UNLOCKED', 'REVOKED')", name="event_type"
        ),
        CheckConstraint("seq_no >= 1", name="seq_positive"),
        CheckConstraint("(event_type = 'GRANTED') = (seq_no = 1)", name="granted_first"),
        CheckConstraint("char_length(btrim(reason)) BETWEEN 1 AND 2000", name="reason_present"),
        UniqueConstraint("grant_id", "seq_no"),
        Index(
            "uq_promotion_grant_events_revoked",
            "grant_id",
            unique=True,
            postgresql_where=text("event_type = 'REVOKED'"),
        ),
        {"schema": "ledger"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger.promotion_grants.id")
    )
    seq_no: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String(16))
    cause: Mapped[str] = mapped_column(String(64))
    cause_ref: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
