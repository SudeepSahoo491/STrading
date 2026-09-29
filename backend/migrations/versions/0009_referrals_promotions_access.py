"""Referrals, referral commissions, the first-1000 promotional bonus, Owned Things content
sessions and licence-certificate access (PDF §0A, §6, §19–§22, §29–§31, §45; owner decisions
D-069 to D-073; engineering specifics D-074).

Tables (``core`` unless noted):

* ``referral_codes`` (one per user; ``referrals_recorded`` is the per-referrer serial counter),
  ``referral_attribution_offers`` (the server-issued confirmation token a referral preview
  hands out, bound to one sign-up ticket) and the append-only ``referrals`` (immutable, one
  referrer, no self-referral, ``sequence_no`` per referrer, written only in the transaction
  that creates the referred account).
* ``ledger.referral_commissions`` (immutable facts, one per source order) and the append-only
  ``ledger.referral_commission_events`` (``PENDING`` → ``CONFIRMED`` | ``CANCELLED``;
  ``CONFIRMED`` → ``REVERSED``). The status is derived by ``ledger.referral_commission_statuses``;
  no commission row is ever changed.
* ``promotion_campaigns`` (the ``FIRST_1000`` campaign with its atomic ``remaining_slots``),
  the append-only ``promotion_eligibility`` (a new account completed its mandatory terms),
  ``ledger.promotion_grants`` and ``ledger.promotion_grant_events`` (``GRANTED``, ``LOCKED``,
  ``UNLOCKED``, ``REVOKED``), with ``ledger.promotion_grant_states``.
* ``ledger.claim_first_1000_bonus(user, consent_policy_version, actor)``: the trusted,
  ``SECURITY DEFINER`` claim (owner correction to D-073, D-074). The consumer API calls it in
  the very transaction that accepts the final mandatory terms document; it re-checks
  eligibility, takes one slot atomically, draws the amount from the database's strong random
  source and writes the eligibility, the grant, the ``GRANTED`` event and the capacity credit.
  The consumer role has EXECUTE on it and no write access to those tables.
* ``content_sessions``, ``owned_item_access_events`` and ``certificate_access_grants``: the
  short-lived authorizations for Owned Things content and licence certificates (D-071, D-072).

Capacity: the adjustment sources gain ``PROMOTIONAL_BONUS`` (+), ``PROMOTIONAL_BONUS_LOCK`` (-),
``PROMOTIONAL_BONUS_UNLOCK`` (+) and ``PROMOTIONAL_BONUS_REVOCATION`` (-). A new guard ties every
commission and promotion capacity entry to its authoritative record (amount, user and state).

Database guards (defence in depth behind the use cases, for every role including the owner):
a referral needs an active code whose counter was just advanced to its serial and an account
created in the same transaction; a commission must equal ``floor(order amount × rate)`` of a
``COMPLETED`` order bought by the referred user; commission and grant events follow their
state machines and are unique per step; a slot number must equal the campaign's decremented
counter; eligibility needs every mandatory consent of the recorded consent-policy version.

Seeds (with audit rows): the ``referrals.commission`` policy (0.5 %, PDF §21; confirmation after
7 days, owner D-064 item 6) and the ``FIRST_1000`` campaign (1000 slots, ₹300–₹500 in whole
rupees; owner D-070, D-073).

Revision ID: 0009_referrals_promotions_access
Revises: 0008_orders_payments
Create Date: 2026-09-29
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0009_referrals_promotions_access"
down_revision: str | None = "0008_orders_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY

CODE_PATTERN = "^REF-[0-9A-HJKMNP-TV-Z]{12}$"
CODE_STATUSES = ("ACTIVE", "BLOCKED")
ATTRIBUTION_SOURCES = ("DEEP_LINK",)
COMMISSION_STATUSES = ("PENDING", "CONFIRMED", "CANCELLED", "REVERSED")
CAMPAIGN_STATUSES = ("OPEN", "CLOSED")
GRANT_EVENTS = ("GRANTED", "LOCKED", "UNLOCKED", "REVOKED")
ACCESS_EVENTS = ("OPEN_SESSION_ISSUED", "OPEN_DENIED", "CONTENT_SERVED", "SYNC")

TABLES = (
    "core.referral_codes",
    "core.referral_attribution_offers",
    "core.referrals",
    "ledger.referral_commissions",
    "ledger.referral_commission_events",
    "core.promotion_campaigns",
    "core.promotion_eligibility",
    "ledger.promotion_grants",
    "ledger.promotion_grant_events",
    "core.content_sessions",
    "core.owned_item_access_events",
    "core.certificate_access_grants",
)
APPEND_ONLY = (
    "core.referrals",
    "ledger.referral_commissions",
    "ledger.referral_commission_events",
    "core.promotion_eligibility",
    "ledger.promotion_grants",
    "ledger.promotion_grant_events",
    "core.content_sessions",
    "core.owned_item_access_events",
    "core.certificate_access_grants",
)
VIEWS = ("ledger.referral_commission_statuses", "ledger.promotion_grant_states")
FUNCTIONS = (
    "core.guard_referral_code()",
    "core.guard_referral_offer()",
    "core.guard_referral()",
    "ledger.guard_referral_commission()",
    "ledger.guard_referral_commission_event()",
    "core.guard_promotion_campaign()",
    "core.guard_promotion_eligibility()",
    "ledger.guard_promotion_grant()",
    "ledger.guard_promotion_grant_event()",
    "ledger.guard_capacity_source()",
    "core.guard_access_grant()",
    "ledger.random_public_id(text)",
    "ledger.claim_first_1000_bonus(uuid, integer, text)",
)

# The capacity adjustment sources after this migration (0008 had the first two groups).
CREDIT_SOURCES_0008 = ("SELLER_SALE_REWARD", "REFERRAL_COMMISSION")
DEDUCTION_SOURCES_0008 = (
    "SELLER_OVERPAYMENT",
    "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION_REVERSAL",
)
CREDIT_SOURCES = (*CREDIT_SOURCES_0008, "PROMOTIONAL_BONUS", "PROMOTIONAL_BONUS_UNLOCK")
DEDUCTION_SOURCES = (
    *DEDUCTION_SOURCES_0008,
    "PROMOTIONAL_BONUS_LOCK",
    "PROMOTIONAL_BONUS_REVOCATION",
)

SEED_ACTOR = "system:migration"
POLICIES: tuple[tuple[str, dict[str, object], str], ...] = (
    (
        "referrals.commission",
        # PDF §21: 0.5 %, one level. Owner D-064 item 6: confirmed 7 days after COMPLETED.
        {"rate_bps": 50, "confirmation_delay_hours": 168, "max_levels": 1},
        "One-level referral commission 0.5% (PDF §21), confirmed after 7 days (owner D-064)",
    ),
)
CAMPAIGN = {
    "code": "FIRST_1000",
    "total_slots": 1000,
    "min_amount_paise": 30_000,
    "max_amount_paise": 50_000,
    "amount_step_paise": 100,
}
CAMPAIGN_REASON = "First-1000 promotional bonus, random Rs 300-500 (owner decisions D-070, D-073)"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _str(name: str, length: int, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.String(length=length), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str, *, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def _uq(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


# ---- referrals ------------------------------------------------------------------------------
def _create_referrals() -> None:
    op.create_table(
        "referral_codes",
        _uuid("id"),
        _uuid("user_id"),
        _str("code", 16),
        sa.Column("status", sa.String(16), server_default="ACTIVE", nullable=False),
        sa.Column("referrals_recorded", sa.Integer(), server_default="0", nullable=False),
        _now("created_at"),
        _now("updated_at"),
        _pk("referral_codes"),
        _uq("referral_codes", "user_id"),
        _uq("referral_codes", "code"),
        _fk("referral_codes", "user_id", "core.users"),
        _ck("referral_codes", "code_format", f"code ~ '{CODE_PATTERN}'"),
        _ck("referral_codes", "status", _in("status", CODE_STATUSES)),
        _ck("referral_codes", "counter_not_negative", "referrals_recorded >= 0"),
        schema="core",
    )
    op.create_table(
        "referral_attribution_offers",
        _uuid("id"),
        _uuid("signup_challenge_id"),
        _uuid("referral_code_id"),
        sa.Column("offer_hash", sa.LargeBinary(), nullable=False),
        _ts("expires_at", nullable=False),
        _ts("consumed_at"),
        _now("created_at"),
        _pk("referral_attribution_offers"),
        _uq("referral_attribution_offers", "offer_hash"),
        _fk("referral_attribution_offers", "signup_challenge_id", "core.auth_challenges"),
        _fk("referral_attribution_offers", "referral_code_id", "core.referral_codes"),
        _ck("referral_attribution_offers", "expiry_after_creation", "expires_at > created_at"),
        schema="core",
    )
    op.create_index(
        "ix_referral_attribution_offers_expires_at",
        "referral_attribution_offers",
        ["expires_at"],
        schema="core",
    )
    op.create_table(
        "referrals",
        _uuid("id"),
        _uuid("referrer_user_id"),
        _uuid("referred_user_id"),
        _uuid("referral_code_id"),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        _str("attribution_source", 16),
        _ts("confirmed_at", nullable=False),
        _now("created_at"),
        _pk("referrals"),
        _uq("referrals", "referred_user_id"),
        _uq("referrals", "referrer_user_id", "sequence_no"),
        _fk("referrals", "referrer_user_id", "core.users"),
        _fk("referrals", "referred_user_id", "core.users"),
        _fk("referrals", "referral_code_id", "core.referral_codes"),
        _ck("referrals", "no_self_referral", "referrer_user_id <> referred_user_id"),
        _ck("referrals", "sequence_positive", "sequence_no >= 1"),
        _ck("referrals", "attribution_source", _in("attribution_source", ATTRIBUTION_SOURCES)),
        schema="core",
    )
    op.create_table(
        "referral_commissions",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("referral_id"),
        _uuid("referrer_user_id"),
        _uuid("referred_user_id"),
        _uuid("source_order_id"),
        sa.Column("gross_transaction_value_paise", sa.BigInteger(), nullable=False),
        sa.Column("commission_rate_bps", sa.Integer(), nullable=False),
        sa.Column("commission_amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("commission_policy_version", sa.Integer(), nullable=False),
        _ts("confirm_after", nullable=False),
        _now("created_at"),
        _pk("referral_commissions"),
        _uq("referral_commissions", "public_id"),
        _uq("referral_commissions", "source_order_id"),
        _fk("referral_commissions", "referral_id", "core.referrals"),
        _fk("referral_commissions", "referrer_user_id", "core.users"),
        _fk("referral_commissions", "referred_user_id", "core.users"),
        _fk("referral_commissions", "source_order_id", "core.orders"),
        _ck("referral_commissions", "gross_positive", "gross_transaction_value_paise > 0"),
        _ck("referral_commissions", "rate_range", "commission_rate_bps BETWEEN 1 AND 10000"),
        _ck(
            "referral_commissions",
            "amount_range",
            "commission_amount_paise > 0 "
            "AND commission_amount_paise <= gross_transaction_value_paise",
        ),
        _ck("referral_commissions", "policy_version_positive", "commission_policy_version >= 1"),
        _ck("referral_commissions", "one_level", "referrer_user_id <> referred_user_id"),
        schema="ledger",
    )
    op.create_index(
        "ix_referral_commissions_referrer_user_id_created_at",
        "referral_commissions",
        ["referrer_user_id", "created_at"],
        schema="ledger",
    )
    op.create_index(
        "ix_referral_commissions_confirm_after",
        "referral_commissions",
        ["confirm_after"],
        schema="ledger",
    )
    op.create_table(
        "referral_commission_events",
        _uuid("id"),
        _uuid("commission_id"),
        _str("to_status", 16),
        _str("reason", 64),
        _str("actor", 64),
        _now("created_at"),
        _pk("referral_commission_events"),
        _uq("referral_commission_events", "commission_id", "to_status"),
        _fk("referral_commission_events", "commission_id", "ledger.referral_commissions"),
        _ck("referral_commission_events", "to_status", _in("to_status", COMMISSION_STATUSES)),
        schema="ledger",
    )
    # A pending commission leaves PENDING exactly once: CONFIRMED or CANCELLED, never both.
    op.create_index(
        "uq_referral_commission_events_exit",
        "referral_commission_events",
        ["commission_id"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("to_status IN ('CONFIRMED', 'CANCELLED')"),
    )


# ---- first-1000 promotion ---------------------------------------------------------------------
def _create_promotions() -> None:
    op.create_table(
        "promotion_campaigns",
        _uuid("id"),
        _str("code", 32),
        sa.Column("total_slots", sa.Integer(), nullable=False),
        sa.Column("remaining_slots", sa.Integer(), nullable=False),
        sa.Column("min_amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("max_amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("amount_step_paise", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), server_default="OPEN", nullable=False),
        _now("starts_at"),
        _now("created_at"),
        _now("updated_at"),
        _pk("promotion_campaigns"),
        _uq("promotion_campaigns", "code"),
        _ck("promotion_campaigns", "code_format", "code ~ '^[A-Z][A-Z0-9_]{2,31}$'"),
        _ck("promotion_campaigns", "slots", "total_slots > 0"),
        _ck(
            "promotion_campaigns",
            "remaining_range",
            "remaining_slots >= 0 AND remaining_slots <= total_slots",
        ),
        _ck(
            "promotion_campaigns",
            "amount_range",
            "min_amount_paise > 0 AND min_amount_paise <= max_amount_paise "
            "AND amount_step_paise > 0 AND min_amount_paise % amount_step_paise = 0 "
            "AND max_amount_paise % amount_step_paise = 0",
        ),
        _ck("promotion_campaigns", "status", _in("status", CAMPAIGN_STATUSES)),
        _ck(
            "promotion_campaigns",
            "closed_iff_exhausted",
            "(status = 'CLOSED') = (remaining_slots = 0)",
        ),
        schema="core",
    )
    op.create_table(
        "promotion_eligibility",
        _uuid("id"),
        _uuid("campaign_id"),
        _uuid("user_id"),
        sa.Column("consent_policy_version", sa.Integer(), nullable=False),
        _now("eligible_at"),
        _pk("promotion_eligibility"),
        _uq("promotion_eligibility", "campaign_id", "user_id"),
        _fk("promotion_eligibility", "campaign_id", "core.promotion_campaigns"),
        _fk("promotion_eligibility", "user_id", "core.users"),
        _ck("promotion_eligibility", "policy_version_positive", "consent_policy_version >= 1"),
        schema="core",
    )
    op.create_index(
        "ix_promotion_eligibility_campaign_id_eligible_at",
        "promotion_eligibility",
        ["campaign_id", "eligible_at"],
        schema="core",
    )
    op.create_table(
        "promotion_grants",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("campaign_id"),
        _uuid("user_id"),
        sa.Column("slot_no", sa.Integer(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        _ts("eligible_at", nullable=False),
        _now("created_at"),
        _pk("promotion_grants"),
        _uq("promotion_grants", "public_id"),
        _uq("promotion_grants", "campaign_id", "user_id"),
        _uq("promotion_grants", "campaign_id", "slot_no"),
        _fk("promotion_grants", "campaign_id", "core.promotion_campaigns"),
        _fk("promotion_grants", "user_id", "core.users"),
        _ck("promotion_grants", "slot_positive", "slot_no >= 1"),
        _ck("promotion_grants", "amount_positive", "amount_paise > 0"),
        schema="ledger",
    )
    op.create_index("ix_promotion_grants_user_id", "promotion_grants", ["user_id"], schema="ledger")
    op.create_table(
        "promotion_grant_events",
        _uuid("id"),
        _uuid("grant_id"),
        sa.Column("seq_no", sa.Integer(), nullable=False),
        _str("event_type", 16),
        _str("cause", 64),
        _uuid("cause_ref", nullable=True),
        _str("actor", 64),
        sa.Column("reason", sa.Text(), nullable=False),
        _now("created_at"),
        _pk("promotion_grant_events"),
        _uq("promotion_grant_events", "grant_id", "seq_no"),
        _fk("promotion_grant_events", "grant_id", "ledger.promotion_grants"),
        _ck("promotion_grant_events", "event_type", _in("event_type", GRANT_EVENTS)),
        _ck("promotion_grant_events", "seq_positive", "seq_no >= 1"),
        _ck("promotion_grant_events", "granted_first", "(event_type = 'GRANTED') = (seq_no = 1)"),
        _ck(
            "promotion_grant_events",
            "reason_present",
            "char_length(btrim(reason)) BETWEEN 1 AND 2000",
        ),
        schema="ledger",
    )
    op.create_index(
        "uq_promotion_grant_events_revoked",
        "promotion_grant_events",
        ["grant_id"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("event_type = 'REVOKED'"),
    )


# ---- Owned Things and certificates: short-lived authorizations ------------------------------
def _create_access() -> None:
    op.create_table(
        "content_sessions",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("owned_item_id"),
        _uuid("user_id"),
        _uuid("user_session_id"),
        _uuid("license_id"),
        _uuid("product_version_id"),
        _ts("expires_at", nullable=False),
        _now("created_at"),
        _pk("content_sessions"),
        _uq("content_sessions", "public_id"),
        _fk("content_sessions", "owned_item_id", "core.owned_items"),
        _fk("content_sessions", "user_id", "core.users"),
        _fk("content_sessions", "user_session_id", "core.user_sessions"),
        _fk("content_sessions", "license_id", "core.licenses"),
        _fk("content_sessions", "product_version_id", "core.product_versions"),
        _ck("content_sessions", "expiry_after_creation", "expires_at > created_at"),
        schema="core",
    )
    op.create_index(
        "ix_content_sessions_user_id_created_at",
        "content_sessions",
        ["user_id", "created_at"],
        schema="core",
    )
    op.create_table(
        "owned_item_access_events",
        _uuid("id"),
        _uuid("owned_item_id"),
        _uuid("user_id"),
        _uuid("user_session_id", nullable=True),
        _uuid("content_session_id", nullable=True),
        _str("event_type", 24),
        _str("reason", 64, nullable=True),
        _now("created_at"),
        _pk("owned_item_access_events"),
        _fk("owned_item_access_events", "owned_item_id", "core.owned_items"),
        _fk("owned_item_access_events", "user_id", "core.users"),
        _fk("owned_item_access_events", "user_session_id", "core.user_sessions"),
        _fk("owned_item_access_events", "content_session_id", "core.content_sessions"),
        _ck("owned_item_access_events", "event_type", _in("event_type", ACCESS_EVENTS)),
        schema="core",
    )
    op.create_index(
        "ix_owned_item_access_events_owned_item_id_created_at",
        "owned_item_access_events",
        ["owned_item_id", "created_at"],
        schema="core",
    )
    op.create_table(
        "certificate_access_grants",
        _uuid("id"),
        _str("public_id", 16),
        _uuid("license_id"),
        _uuid("user_id"),
        _uuid("user_session_id"),
        _ts("expires_at", nullable=False),
        _now("created_at"),
        _pk("certificate_access_grants"),
        _uq("certificate_access_grants", "public_id"),
        _fk("certificate_access_grants", "license_id", "core.licenses"),
        _fk("certificate_access_grants", "user_id", "core.users"),
        _fk("certificate_access_grants", "user_session_id", "core.user_sessions"),
        _ck("certificate_access_grants", "expiry_after_creation", "expires_at > created_at"),
        schema="core",
    )
    op.create_index(
        "ix_certificate_access_grants_user_id_created_at",
        "certificate_access_grants",
        ["user_id", "created_at"],
        schema="core",
    )


def _extend_capacity_sources() -> None:
    """D-070, D-073: the promotional bonus and its lock, unlock and revocation entries."""
    table = "resale_capacity_adjustments"
    op.drop_constraint(op.f(f"ck_{table}_source_sign"), table, schema="ledger", type_="check")
    op.drop_constraint(op.f(f"ck_{table}_source_type"), table, schema="ledger", type_="check")
    _source_checks(CREDIT_SOURCES, DEDUCTION_SOURCES)


def _source_checks(positive: Sequence[str], negative: Sequence[str]) -> None:
    table = "resale_capacity_adjustments"
    op.create_check_constraint(
        op.f(f"ck_{table}_source_type"),
        table,
        f"source_type IS NULL OR {_in('source_type', (*positive, *negative))}",
        schema="ledger",
    )
    op.create_check_constraint(
        op.f(f"ck_{table}_source_sign"),
        table,
        "source_type IS NULL OR (lot_id IS NULL AND adjustment_kind = 'DELTA' AND ("
        f"({_in('source_type', positive)} AND amount_paise > 0) OR "
        f"({_in('source_type', negative)} AND amount_paise < 0)))",
        schema="ledger",
    )


# ---- guards ----------------------------------------------------------------------------------
GUARD_REFERRAL_CODE = """
CREATE FUNCTION core.guard_referral_code() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'ACTIVE' OR NEW.referrals_recorded <> 0 THEN
            RAISE EXCEPTION 'a referral code starts ACTIVE with no referrals'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF (NEW.id, NEW.user_id, NEW.code, NEW.created_at)
       IS DISTINCT FROM (OLD.id, OLD.user_id, OLD.code, OLD.created_at) THEN
        RAISE EXCEPTION 'a referral code never changes its owner or value'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.referrals_recorded NOT IN (OLD.referrals_recorded, OLD.referrals_recorded + 1) THEN
        RAISE EXCEPTION 'the referral serial only advances by one'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.referrals_recorded <> OLD.referrals_recorded
       AND (OLD.status <> 'ACTIVE' OR NEW.status <> 'ACTIVE') THEN
        RAISE EXCEPTION 'a blocked referral code records no referral'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_REFERRAL_OFFER = """
CREATE FUNCTION core.guard_referral_offer() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.id, NEW.signup_challenge_id, NEW.referral_code_id, NEW.offer_hash, NEW.expires_at,
        NEW.created_at) IS DISTINCT FROM (OLD.id, OLD.signup_challenge_id,
        OLD.referral_code_id, OLD.offer_hash, OLD.expires_at, OLD.created_at)
       OR OLD.consumed_at IS NOT NULL OR NEW.consumed_at IS NULL THEN
        RAISE EXCEPTION 'a referral offer is only consumed, once'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_REFERRAL = """
CREATE FUNCTION core.guard_referral() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    code_row core.referral_codes%ROWTYPE;
    referred_created timestamptz;
    referrer_status text;
BEGIN
    SELECT * INTO code_row FROM core.referral_codes WHERE id = NEW.referral_code_id;
    IF NOT FOUND OR code_row.user_id <> NEW.referrer_user_id OR code_row.status <> 'ACTIVE'
       OR code_row.referrals_recorded <> NEW.sequence_no THEN
        RAISE EXCEPTION 'a referral needs the referrer''s active code and its next serial'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT created_at INTO referred_created FROM core.users WHERE id = NEW.referred_user_id;
    IF referred_created IS DISTINCT FROM now() THEN
        RAISE EXCEPTION 'a referral is recorded only when the referred account is created'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT status INTO referrer_status FROM core.users WHERE id = NEW.referrer_user_id;
    IF referrer_status IS DISTINCT FROM 'ACTIVE' THEN
        RAISE EXCEPTION 'the referrer account is not active'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_COMMISSION = """
CREATE FUNCTION ledger.guard_referral_commission() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    ref core.referrals%ROWTYPE;
    order_row core.orders%ROWTYPE;
BEGIN
    SELECT * INTO ref FROM core.referrals WHERE id = NEW.referral_id;
    IF NOT FOUND OR ref.referrer_user_id <> NEW.referrer_user_id
       OR ref.referred_user_id <> NEW.referred_user_id THEN
        RAISE EXCEPTION 'a commission follows its recorded one-level referral'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT * INTO order_row FROM core.orders WHERE id = NEW.source_order_id;
    IF NOT FOUND OR order_row.status <> 'COMPLETED'
       OR order_row.buyer_user_id <> NEW.referred_user_id
       OR order_row.amount_paise <> NEW.gross_transaction_value_paise THEN
        RAISE EXCEPTION 'a commission needs a COMPLETED purchase by the referred user'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.commission_amount_paise
       <> (NEW.gross_transaction_value_paise * NEW.commission_rate_bps) / 10000 THEN
        RAISE EXCEPTION 'the commission must be the rate applied to the purchase, rounded down'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.confirm_after <= now() THEN
        RAISE EXCEPTION 'a commission is confirmed only after its delay'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_COMMISSION_EVENT = """
CREATE FUNCTION ledger.guard_referral_commission_event() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    due timestamptz;
BEGIN
    IF NEW.to_status = 'PENDING' THEN
        IF EXISTS (SELECT 1 FROM ledger.referral_commission_events
                   WHERE commission_id = NEW.commission_id) THEN
            RAISE EXCEPTION 'PENDING is a commission''s first status'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.to_status IN ('CONFIRMED', 'CANCELLED') AND NOT EXISTS (
        SELECT 1 FROM ledger.referral_commission_events
        WHERE commission_id = NEW.commission_id AND to_status = 'PENDING') THEN
        RAISE EXCEPTION 'only a pending commission is confirmed or cancelled'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.to_status = 'CONFIRMED' THEN
        SELECT confirm_after INTO due FROM ledger.referral_commissions
        WHERE id = NEW.commission_id;
        IF due > now() THEN
            RAISE EXCEPTION 'a commission is not confirmed before its delay ends'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.to_status = 'REVERSED' AND NOT EXISTS (
        SELECT 1 FROM ledger.referral_commission_events
        WHERE commission_id = NEW.commission_id AND to_status = 'CONFIRMED') THEN
        RAISE EXCEPTION 'only a confirmed commission is reversed'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_CAMPAIGN = """
CREATE FUNCTION core.guard_promotion_campaign() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.id, NEW.code, NEW.total_slots, NEW.min_amount_paise, NEW.max_amount_paise,
        NEW.amount_step_paise, NEW.starts_at, NEW.created_at)
       IS DISTINCT FROM (OLD.id, OLD.code, OLD.total_slots, OLD.min_amount_paise,
        OLD.max_amount_paise, OLD.amount_step_paise, OLD.starts_at, OLD.created_at) THEN
        RAISE EXCEPTION 'a promotion campaign''s terms never change'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.remaining_slots <> OLD.remaining_slots - 1 THEN
        RAISE EXCEPTION 'the remaining promotion count only goes down by one'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_ELIGIBILITY = """
CREATE FUNCTION core.guard_promotion_eligibility() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    policy jsonb;
    doc text;
    user_row core.users%ROWTYPE;
    campaign_start timestamptz;
BEGIN
    SELECT * INTO user_row FROM core.users WHERE id = NEW.user_id;
    SELECT starts_at INTO campaign_start FROM core.promotion_campaigns WHERE id = NEW.campaign_id;
    -- Account status is not an eligibility condition (owner, D-075): it only sets whether
    -- the granted bonus is usable, locked or removed.
    IF NOT FOUND OR user_row.created_at < campaign_start THEN
        RAISE EXCEPTION 'only a new account becomes eligible'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT params INTO policy FROM core.policy_versions
    WHERE policy_key = 'consent.requirements' AND version = NEW.consent_policy_version;
    IF policy IS NULL THEN
        RAISE EXCEPTION 'eligibility needs a published consent policy'
            USING ERRCODE = 'check_violation';
    END IF;
    FOR doc IN
        SELECT DISTINCT jsonb_array_elements_text(value) FROM jsonb_each(policy -> 'capabilities')
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM core.consent_records
            WHERE user_id = NEW.user_id AND document_type = doc
              AND document_version = policy -> 'documents' ->> doc) THEN
            RAISE EXCEPTION 'eligibility needs every mandatory document accepted'
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END
$$
"""

GUARD_GRANT = """
CREATE FUNCTION ledger.guard_promotion_grant() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    campaign core.promotion_campaigns%ROWTYPE;
BEGIN
    SELECT * INTO campaign FROM core.promotion_campaigns WHERE id = NEW.campaign_id;
    IF NOT FOUND OR NEW.slot_no <> campaign.total_slots - campaign.remaining_slots THEN
        RAISE EXCEPTION 'a grant takes exactly the slot the counter just released'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.amount_paise < campaign.min_amount_paise OR NEW.amount_paise > campaign.max_amount_paise
       OR NEW.amount_paise % campaign.amount_step_paise <> 0 THEN
        RAISE EXCEPTION 'the bonus amount is outside the campaign range'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.promotion_eligibility
                   WHERE campaign_id = NEW.campaign_id AND user_id = NEW.user_id) THEN
        RAISE EXCEPTION 'a grant needs a completed registration'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_GRANT_EVENT = """
CREATE FUNCTION ledger.guard_promotion_grant_event() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    last_event ledger.promotion_grant_events%ROWTYPE;
BEGIN
    SELECT * INTO last_event FROM ledger.promotion_grant_events
    WHERE grant_id = NEW.grant_id ORDER BY seq_no DESC LIMIT 1;
    IF NOT FOUND THEN
        IF NEW.event_type <> 'GRANTED' OR NEW.seq_no <> 1 THEN
            RAISE EXCEPTION 'a grant''s history starts with GRANTED'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.seq_no <> last_event.seq_no + 1 THEN
        RAISE EXCEPTION 'grant events are strictly sequential'
            USING ERRCODE = 'check_violation';
    END IF;
    IF last_event.event_type = 'REVOKED'
       OR (NEW.event_type = 'LOCKED' AND last_event.event_type NOT IN ('GRANTED', 'UNLOCKED'))
       OR (NEW.event_type = 'UNLOCKED' AND last_event.event_type <> 'LOCKED')
       OR NEW.event_type = 'GRANTED' THEN
        RAISE EXCEPTION 'this grant event does not follow the previous one'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_CAPACITY_SOURCE = """
CREATE FUNCTION ledger.guard_capacity_source() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    grant_row ledger.promotion_grants%ROWTYPE;
    event_row ledger.promotion_grant_events%ROWTYPE;
    previous text;
    expected text;
BEGIN
    IF NEW.source_type = 'REFERRAL_COMMISSION' THEN
        IF NOT EXISTS (
            SELECT 1 FROM ledger.referral_commissions c
            JOIN ledger.referral_commission_events e
              ON e.commission_id = c.id AND e.to_status = 'CONFIRMED'
            WHERE c.id = NEW.source_ref AND c.referrer_user_id = NEW.user_id
              AND c.commission_amount_paise = NEW.amount_paise) THEN
            RAISE EXCEPTION 'a commission credit needs its confirmed commission'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.source_type = 'REFERRAL_COMMISSION_REVERSAL' THEN
        IF NOT EXISTS (
            SELECT 1 FROM ledger.referral_commission_events
            WHERE commission_id = NEW.source_ref AND to_status = 'REVERSED') THEN
            RAISE EXCEPTION 'a commission reversal needs its reversed commission'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.source_type = 'PROMOTIONAL_BONUS' THEN
        SELECT * INTO grant_row FROM ledger.promotion_grants WHERE id = NEW.source_ref;
        IF NOT FOUND OR grant_row.user_id <> NEW.user_id
           OR grant_row.amount_paise <> NEW.amount_paise THEN
            RAISE EXCEPTION 'a promotional credit must equal its grant'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.source_type IN ('PROMOTIONAL_BONUS_LOCK', 'PROMOTIONAL_BONUS_UNLOCK',
                              'PROMOTIONAL_BONUS_REVOCATION') THEN
        expected := CASE NEW.source_type
            WHEN 'PROMOTIONAL_BONUS_LOCK' THEN 'LOCKED'
            WHEN 'PROMOTIONAL_BONUS_UNLOCK' THEN 'UNLOCKED'
            ELSE 'REVOKED' END;
        SELECT * INTO event_row FROM ledger.promotion_grant_events WHERE id = NEW.source_ref;
        SELECT * INTO grant_row FROM ledger.promotion_grants WHERE id = event_row.grant_id;
        IF event_row.id IS NULL OR event_row.event_type <> expected
           OR grant_row.user_id <> NEW.user_id
           OR abs(NEW.amount_paise) <> grant_row.amount_paise THEN
            RAISE EXCEPTION 'a promotional entry must follow its grant event exactly'
                USING ERRCODE = 'check_violation';
        END IF;
        IF expected = 'REVOKED' THEN
            SELECT event_type INTO previous FROM ledger.promotion_grant_events
            WHERE grant_id = event_row.grant_id AND seq_no = event_row.seq_no - 1;
            IF previous = 'LOCKED' THEN
                RAISE EXCEPTION 'a locked bonus was already removed'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_ACCESS_GRANT = """
CREATE FUNCTION core.guard_access_grant() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    session_user_id uuid;
    session_revoked timestamptz;
BEGIN
    SELECT user_id, revoked_at INTO session_user_id, session_revoked
    FROM core.user_sessions WHERE id = NEW.user_session_id;
    IF session_user_id IS DISTINCT FROM NEW.user_id OR session_revoked IS NOT NULL THEN
        RAISE EXCEPTION 'an access grant is bound to the caller''s live session'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.expires_at > now() + interval '15 minutes' THEN
        RAISE EXCEPTION 'an access grant is short-lived'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.licenses
                   WHERE id = NEW.license_id AND grantee_user_id = NEW.user_id) THEN
        RAISE EXCEPTION 'an access grant needs the caller''s licence'
            USING ERRCODE = 'check_violation';
    END IF;
    -- Nested: NEW.owned_item_id exists only on content_sessions (no short-circuit in SQL).
    IF TG_TABLE_NAME = 'content_sessions' THEN
        IF NOT EXISTS (
            SELECT 1 FROM core.owned_items o JOIN core.licenses l ON l.id = o.license_id
            WHERE o.id = NEW.owned_item_id AND o.user_id = NEW.user_id
              AND o.access_status = 'ACTIVE' AND l.status = 'ACTIVE'
              AND l.id = NEW.license_id) THEN
            RAISE EXCEPTION 'content opens only for an active owned item and licence'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# D-041 public IDs, drawn from the strong random source (gen_random_uuid). Bytes 0-5 and 10-15
# of a version-4 UUID are fully random; each gives one Crockford Base32 character (256 = 8 x 32).
RANDOM_PUBLIC_ID = """
CREATE FUNCTION ledger.random_public_id(p_prefix text) RETURNS text
LANGUAGE sql VOLATILE SET search_path = pg_catalog, pg_temp AS $$
SELECT p_prefix || '-' || string_agg(
    substr('0123456789ABCDEFGHJKMNPQRSTVWXYZ', get_byte(r.bytes, i.position) % 32 + 1, 1),
    '' ORDER BY i.ordinality)
FROM (SELECT decode(replace(gen_random_uuid()::text, '-', ''), 'hex') AS bytes) r,
     unnest(ARRAY[0, 1, 2, 3, 4, 5, 10, 11, 12, 13, 14, 15])
         WITH ORDINALITY AS i(position, ordinality)
$$
"""

# Owner correction (2026-09-29): the bonus is granted in the transaction that accepts the final
# mandatory terms document, with no worker. The consumer API may call only this function; it
# decides everything itself and silently grants nothing when the account is not eligible, the
# user already has a grant or the campaign is closed. Any failure rolls the caller's whole
# transaction back, so no slot is consumed. The table guards still apply to every write.
# Account status is NOT an eligibility condition (owner, D-075): it sets only the bonus's usable
# state. An account already under a temporary restriction gets the grant LOCKED at once (an
# unblock restores it); one already permanently restricted gets it REVOKED at once (an audited
# removal), exactly as if the status change had come right after the grant.
CLAIM_BONUS = """
CREATE FUNCTION ledger.claim_first_1000_bonus(
    p_user_id uuid, p_consent_policy_version integer, p_actor text
) RETURNS TABLE (
    o_grant_id uuid, o_grant_public_id text, o_slot_no integer, o_amount_paise bigint,
    o_remaining_slots integer, o_adjustment_public_id text, o_state text,
    o_status_cause text, o_status_adjustment_public_id text
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_campaign core.promotion_campaigns%ROWTYPE;
    v_user core.users%ROWTYPE;
    v_policy jsonb;
    v_doc text;
    v_remaining integer;
    v_choices bigint;
    v_limit bigint;
    v_random bigint;
    v_bytes bytea;
    v_amount bigint;
    v_grant uuid := gen_random_uuid();
    v_grant_pid text := ledger.random_public_id('PRM');
    v_adjustment_pid text := ledger.random_public_id('ADJ');
    v_state text := 'USABLE';
    v_cause text;
    v_status_event uuid;
    v_status_adjustment_pid text;
BEGIN
    SELECT * INTO v_campaign FROM core.promotion_campaigns WHERE code = 'FIRST_1000';
    IF NOT FOUND OR v_campaign.status <> 'OPEN' THEN
        RETURN;
    END IF;
    -- Eligibility (owner D-073): a new account that accepted every mandatory document. Its
    -- status is not a condition (D-075). FOR SHARE holds off a concurrent status change until
    -- this transaction ends, so the state set below always matches the committed status.
    SELECT * INTO v_user FROM core.users WHERE id = p_user_id FOR SHARE;
    IF NOT FOUND OR v_user.created_at < v_campaign.starts_at THEN
        RETURN;
    END IF;
    SELECT params INTO v_policy FROM core.policy_versions
    WHERE policy_key = 'consent.requirements' AND version = p_consent_policy_version;
    IF v_policy IS NULL THEN
        RETURN;
    END IF;
    FOR v_doc IN
        SELECT DISTINCT jsonb_array_elements_text(value)
        FROM jsonb_each(v_policy -> 'capabilities')
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM core.consent_records
            WHERE user_id = p_user_id AND document_type = v_doc
              AND document_version = v_policy -> 'documents' ->> v_doc) THEN
            RETURN;
        END IF;
    END LOOP;
    -- One grant per user, even for concurrent calls.
    PERFORM pg_advisory_xact_lock(hashtextextended('promotion:FIRST_1000:' || p_user_id::text, 0));
    IF EXISTS (SELECT 1 FROM ledger.promotion_grants g
               WHERE g.campaign_id = v_campaign.id AND g.user_id = p_user_id) THEN
        RETURN;
    END IF;
    INSERT INTO core.promotion_eligibility (id, campaign_id, user_id, consent_policy_version)
    VALUES (gen_random_uuid(), v_campaign.id, p_user_id, p_consent_policy_version)
    ON CONFLICT (campaign_id, user_id) DO NOTHING;
    -- The atomic claim: the row lock serializes concurrent claims; never below zero.
    UPDATE core.promotion_campaigns c
    SET remaining_slots = c.remaining_slots - 1,
        status = CASE WHEN c.remaining_slots = 1 THEN 'CLOSED' ELSE 'OPEN' END,
        updated_at = now()
    WHERE c.id = v_campaign.id AND c.remaining_slots > 0
    RETURNING c.remaining_slots INTO v_remaining;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    -- A uniform amount on the campaign grid (rejection sampling: no modulo bias).
    v_choices := (v_campaign.max_amount_paise - v_campaign.min_amount_paise)
                 / v_campaign.amount_step_paise + 1;
    v_limit := (4294967296 / v_choices) * v_choices;
    LOOP
        v_bytes := decode(replace(gen_random_uuid()::text, '-', ''), 'hex');
        v_random := (get_byte(v_bytes, 0)::bigint << 24) | (get_byte(v_bytes, 1)::bigint << 16)
                    | (get_byte(v_bytes, 2)::bigint << 8) | get_byte(v_bytes, 3)::bigint;
        EXIT WHEN v_random < v_limit;
    END LOOP;
    v_amount := v_campaign.min_amount_paise + (v_random % v_choices) * v_campaign.amount_step_paise;
    INSERT INTO ledger.promotion_grants (id, public_id, campaign_id, user_id, slot_no,
        amount_paise, eligible_at)
    VALUES (v_grant, v_grant_pid, v_campaign.id, p_user_id,
        v_campaign.total_slots - v_remaining, v_amount, now());
    INSERT INTO ledger.promotion_grant_events (id, grant_id, seq_no, event_type, cause, actor,
        reason)
    VALUES (gen_random_uuid(), v_grant, 1, 'GRANTED', 'REGISTRATION_COMPLETED',
        left(p_actor, 64), 'First-1000 promotional bonus');
    -- The same per-user capacity lock as the application (listings.capacity).
    PERFORM pg_advisory_xact_lock(hashtextextended('capacity:' || p_user_id::text, 0));
    INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise,
        adjustment_kind, reason, actor_type, source_type, source_ref)
    VALUES (gen_random_uuid(), v_adjustment_pid, p_user_id, v_amount, 'DELTA',
        'First-1000 promotional bonus ' || v_grant_pid, 'SYSTEM', 'PROMOTIONAL_BONUS', v_grant);
    -- The usable state follows the account status (owner D-073, D-075).
    IF v_user.status IN ('FROZEN', 'BLOCKED', 'SUSPENDED') THEN
        v_state := 'LOCKED';
    ELSIF v_user.status = 'PERMANENTLY_RESTRICTED' THEN
        v_state := 'REVOKED';
    END IF;
    IF v_state <> 'USABLE' THEN
        v_cause := 'ACCOUNT_' || v_user.status;
        v_status_event := gen_random_uuid();
        v_status_adjustment_pid := ledger.random_public_id('ADJ');
        INSERT INTO ledger.promotion_grant_events (id, grant_id, seq_no, event_type, cause,
            actor, reason)
        VALUES (v_status_event, v_grant, 2, v_state, v_cause, left(p_actor, 64),
            'Account status ' || v_user.status || ' when the bonus was granted');
        INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise,
            adjustment_kind, reason, actor_type, source_type, source_ref)
        VALUES (gen_random_uuid(), v_status_adjustment_pid, p_user_id, -v_amount, 'DELTA',
            'Account status ' || v_user.status || ' (' || v_grant_pid || ')', 'SYSTEM',
            CASE v_state WHEN 'LOCKED' THEN 'PROMOTIONAL_BONUS_LOCK'
                ELSE 'PROMOTIONAL_BONUS_REVOCATION' END,
            v_status_event);
    END IF;
    RETURN QUERY SELECT v_grant, v_grant_pid, v_campaign.total_slots - v_remaining, v_amount,
        v_remaining, v_adjustment_pid, v_state, v_cause, v_status_adjustment_pid;
END
$$
"""

TRIGGERS = (
    ("core.referral_codes", "guard", "BEFORE INSERT OR UPDATE", "core.guard_referral_code()"),
    ("core.referral_attribution_offers", "guard", "BEFORE UPDATE", "core.guard_referral_offer()"),
    ("core.referrals", "guard", "BEFORE INSERT", "core.guard_referral()"),
    (
        "ledger.referral_commissions",
        "guard",
        "BEFORE INSERT",
        "ledger.guard_referral_commission()",
    ),
    (
        "ledger.referral_commission_events",
        "guard",
        "BEFORE INSERT",
        "ledger.guard_referral_commission_event()",
    ),
    ("core.promotion_campaigns", "guard", "BEFORE UPDATE", "core.guard_promotion_campaign()"),
    (
        "core.promotion_eligibility",
        "guard",
        "BEFORE INSERT",
        "core.guard_promotion_eligibility()",
    ),
    ("ledger.promotion_grants", "guard", "BEFORE INSERT", "ledger.guard_promotion_grant()"),
    (
        "ledger.promotion_grant_events",
        "guard",
        "BEFORE INSERT",
        "ledger.guard_promotion_grant_event()",
    ),
    (
        "ledger.resale_capacity_adjustments",
        "source",
        "BEFORE INSERT",
        "ledger.guard_capacity_source()",
    ),
    ("core.content_sessions", "guard", "BEFORE INSERT", "core.guard_access_grant()"),
    ("core.certificate_access_grants", "guard", "BEFORE INSERT", "core.guard_access_grant()"),
)
# Rows that are never deleted although some columns change.
NO_DELETE = ("core.referral_codes", "core.referral_attribution_offers", "core.promotion_campaigns")

VIEW_COMMISSION_STATUS = """
CREATE VIEW ledger.referral_commission_statuses AS
SELECT c.id AS commission_id, s.to_status AS status, s.created_at AS status_at
FROM ledger.referral_commissions c
CROSS JOIN LATERAL (
    SELECT e.to_status, e.created_at FROM ledger.referral_commission_events e
    WHERE e.commission_id = c.id
    ORDER BY array_position(ARRAY['PENDING', 'CONFIRMED', 'CANCELLED', 'REVERSED']::text[],
                            e.to_status::text) DESC
    LIMIT 1
) s
"""

VIEW_GRANT_STATE = """
CREATE VIEW ledger.promotion_grant_states AS
SELECT g.id AS grant_id,
       CASE e.event_type WHEN 'LOCKED' THEN 'LOCKED' WHEN 'REVOKED' THEN 'REVOKED'
            ELSE 'USABLE' END AS state,
       e.seq_no AS last_seq_no, e.created_at AS state_at
FROM ledger.promotion_grants g
CROSS JOIN LATERAL (
    SELECT event_type, seq_no, created_at FROM ledger.promotion_grant_events
    WHERE grant_id = g.id ORDER BY seq_no DESC LIMIT 1
) e
"""


def _create_guards() -> None:
    for statement in (
        GUARD_REFERRAL_CODE,
        GUARD_REFERRAL_OFFER,
        GUARD_REFERRAL,
        GUARD_COMMISSION,
        GUARD_COMMISSION_EVENT,
        GUARD_CAMPAIGN,
        GUARD_ELIGIBILITY,
        GUARD_GRANT,
        GUARD_GRANT_EVENT,
        GUARD_CAPACITY_SOURCE,
        GUARD_ACCESS_GRANT,
        RANDOM_PUBLIC_ID,
        CLAIM_BONUS,
    ):
        op.execute(statement)
    for table, suffix, timing, function in TRIGGERS:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_{suffix} {timing} ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {function}"
        )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in APPEND_ONLY:
        for statement in append_only_guard(table):
            op.execute(statement)
    for table in NO_DELETE:
        short = table.replace(".", "_")
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ops.forbid_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{short}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION ops.forbid_mutation()"
        )
    op.execute(VIEW_COMMISSION_STATUS)
    op.execute(VIEW_GRANT_STATE)
    for view in VIEWS:
        op.execute(owned_by_migrator("VIEW", view))
        op.execute(f"REVOKE ALL ON {view} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {view} TO {APP}, {ADMIN}, {READONLY}")


# ---- grants ----------------------------------------------------------------------------------
def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


def _grants() -> None:
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        _grant("SELECT", table, APP, ADMIN)
        if table != "core.referral_attribution_offers":
            _grant("SELECT", table, READONLY)
    # Reporting never sees the offer token hash.
    _grant(
        "SELECT (id, signup_challenge_id, referral_code_id, expires_at, consumed_at, created_at)",
        "core.referral_attribution_offers",
        READONLY,
    )

    # ---- consumer API: codes, attribution at sign-up, eligibility, access grants --------
    _grant(
        "INSERT (id, user_id, code), UPDATE (referrals_recorded, updated_at)",
        "core.referral_codes",
        APP,
    )
    _grant("INSERT, UPDATE (consumed_at)", "core.referral_attribution_offers", APP)
    _grant("INSERT", "core.referrals", APP)
    # The first-1000 claim: EXECUTE only; the function (owned by the migrator) writes.
    op.execute(
        f"GRANT EXECUTE ON FUNCTION ledger.claim_first_1000_bonus(uuid, integer, text) TO {APP}"
    )
    for table in (
        "core.content_sessions",
        "core.owned_item_access_events",
        "core.certificate_access_grants",
    ):
        _grant("INSERT", table, APP)
    # ---- admin role: finalization and the worker (commissions, promotion), P10 decisions -
    _grant("UPDATE (status, updated_at)", "core.referral_codes", ADMIN)
    for table in (
        "ledger.referral_commissions",
        "ledger.referral_commission_events",
        "ledger.promotion_grants",
        "ledger.promotion_grant_events",
    ):
        _grant("INSERT", table, ADMIN)
    _grant("UPDATE (remaining_slots, status, updated_at)", "core.promotion_campaigns", ADMIN)


def _seed() -> None:
    bind = op.get_bind()
    for key, params, reason in POLICIES:
        existing = bind.execute(
            sa.text("SELECT 1 FROM core.policy_versions WHERE policy_key = :key"), {"key": key}
        ).first()
        if existing is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
                "approved_by, reason) VALUES (:key, 1, CAST(:params AS jsonb), now(), :actor, "
                ":reason)"
            ),
            {
                "key": key,
                "params": json.dumps(params, sort_keys=True),
                "actor": SEED_ACTOR,
                "reason": reason,
            },
        )
        _seed_audit("policy.publish", "policy", key, {"version": 1, "params": params}, reason)
    bind.execute(
        sa.text(
            "INSERT INTO core.promotion_campaigns (id, code, total_slots, remaining_slots, "
            "min_amount_paise, max_amount_paise, amount_step_paise) VALUES (gen_random_uuid(), "
            ":code, :total, :total, :min, :max, :step)"
        ),
        {
            "code": CAMPAIGN["code"],
            "total": CAMPAIGN["total_slots"],
            "min": CAMPAIGN["min_amount_paise"],
            "max": CAMPAIGN["max_amount_paise"],
            "step": CAMPAIGN["amount_step_paise"],
        },
    )
    _seed_audit(
        "promotion.campaign_created", "promotion_campaign", "FIRST_1000", CAMPAIGN, CAMPAIGN_REASON
    )


def _seed_audit(
    action: str, resource_type: str, resource_id: str, after: object, reason: str
) -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, :action, "
            ":resource_type, :resource_id, CAST(:after AS jsonb), :reason)"
        ),
        {
            "actor": SEED_ACTOR,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "after": json.dumps(after, sort_keys=True),
            "reason": reason,
        },
    )


def upgrade() -> None:
    _create_referrals()
    _create_promotions()
    _create_access()
    _extend_capacity_sources()
    _create_guards()
    _grants()
    _seed()


def downgrade() -> None:
    table = "resale_capacity_adjustments"
    op.execute(f"DROP TRIGGER IF EXISTS trg_ledger_{table}_source ON ledger.{table}")
    op.drop_constraint(op.f(f"ck_{table}_source_sign"), table, schema="ledger", type_="check")
    op.drop_constraint(op.f(f"ck_{table}_source_type"), table, schema="ledger", type_="check")
    _source_checks(CREDIT_SOURCES_0008, DEDUCTION_SOURCES_0008)
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {view}")
    for qualified in reversed(TABLES):
        schema, name = qualified.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    # The seeded policy and its audit rows stay: policy versions and audit logs are append-only.
