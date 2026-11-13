"""Behaviour accounts, account status history and restrictions, referral accountability, false-UTR
incidents and the account penalty ledger, risk review cases and listing risk assessments,
product reports, session security events and blocked phones (PDF §0A, §11, §17, §18, §21A,
§33, §40–§43, §75; owner decisions D-076; engineering specifics D-077).

Tables (``core`` unless noted):

* ``user_status_events`` (append-only): every account status change, with its reason, actor and
  case. ``core.users.status`` can change **only** through ``core.change_user_status`` (a
  trusted ``SECURITY DEFINER`` function), which writes the event and points the user row at it
  in the same statement; a guard rejects any other status change, for every role. The retired
  ``PERMANENTLY_RESTRICTED`` status can never be entered again (owner, D-076 item 2); existing
  holders move to ``FROZEN``.
* ``account_restrictions``: why an account is restricted (``BEHAVIOUR_FLOOR``,
  ``REFERRAL_ACCOUNTABILITY``, ``ADMIN_DECISION``), linked to its case; at most one active
  restriction per source; a restriction is only ever lifted, never edited or deleted.
* ``ledger.behaviour_accounts``: the per-user score projection (10.0 at creation, hard bounds
  4.0–10.0, owner D-076 item 3). Only the behaviour-event guard (``SECURITY DEFINER``) changes
  it, after checking that each event starts from the current score, so events form one
  unbroken chain.
* ``case_help_requests`` (append-only): a restricted user asked for help on their open case.
* ``referral_accountability_cases`` and their append-only ``..._case_items`` (D-076 item 1).
* ``false_utr_incidents`` (append-only, numbered per buyer) and ``ledger.account_penalty_entries``
  (append-only, signed: penalties negative, settlements and reversals positive), with the
  ``ledger.account_penalty_balances`` view (D-076 item 4). ``core.orders`` gains
  ``outstanding_penalty_paise``, set by the database at order creation.
* ``risk_review_cases`` (listing, product and user reviews), ``listing_risk_assessments``
  (append-only), ``content_reports`` and ``session_security_events`` (append-only).
* ``blocked_phones`` (B4): an audited block list, lifted but never deleted.

Changes: ``core.fraud_signals`` gains listing, product and de-duplication columns; behaviour
events are bounded to 4.0–10.0 and an admin restoration is recorded once per case; the
intervention-case decisions drop ``PERMANENT_RESTRICTION`` and add ``RESTORE_POINTS`` and
``KEEP_RESTRICTED``; sessions gain the ``REPLACED`` and ``PHONE_CHANGED`` revocation reasons
and **one active session per account** (owner, D-076 item 6), older duplicates being revoked;
changing a user's phone hash revokes every session (B5).

Seeds (with audit rows): ``behaviour.recovery`` (owner values, D-076 item 3),
``referrals.accountability`` (PDF §21A and owner, D-076 item 1) and ``fraud.risk``
(engineering thresholds: they only classify risk, never punish, §40). There is **no** penalty
policy: an admin enters each false-UTR penalty amount on the buyer's penalty case (owner, Q-054).

Revision ID: 0010_behaviour_fraud_controls
Revises: 0009_referrals_promotions_access
Create Date: 2026-09-29
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, balance_view, owned_by_migrator

revision: str = "0010_behaviour_fraud_controls"
down_revision: str | None = "0009_referrals_promotions_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY

CODE_FORMAT = "^[A-Z][A-Z0-9_]{2,39}$"
# Every status an account may move to (PERMANENTLY_RESTRICTED is retired, D-076 item 2).
ENTERABLE_STATUSES = ("ACTIVE", "FROZEN", "BLOCKED", "SUSPENDED", "DELETION_PENDING", "DELETED")
RESTRICTION_SOURCES = ("BEHAVIOUR_FLOOR", "REFERRAL_ACCOUNTABILITY", "ADMIN_DECISION")
HELP_CASE_TYPES = ("INTERVENTION", "REFERRAL_ACCOUNTABILITY")
ACCOUNTABILITY_RULES = ("TEN_DISTINCT_RESTRICTED", "FIRST_FOUR_RESTRICTED")
ACCOUNTABILITY_DECISIONS = ("LIFT_RESTRICTION", "KEEP_RESTRICTED")
PENALTY_ENTRY_TYPES = ("FALSE_UTR_PENALTY", "SETTLEMENT", "REVERSAL")
REVIEW_SUBJECTS = ("LISTING", "PRODUCT", "USER")
REVIEW_STATUSES = ("OPEN", "UNDER_REVIEW", "ACTION_REQUIRED", "RESOLVED", "REJECTED")
REVIEW_OPEN = ("OPEN", "UNDER_REVIEW", "ACTION_REQUIRED")
RISK_CLASSES = ("LOW", "MEDIUM", "HIGH")
PRICE_RESULTS = (*RISK_CLASSES, "INSUFFICIENT_DATA")
JUMP_RESULTS = (*RISK_CLASSES, "NOT_APPLICABLE")
# PDF §11 and §33 report categories, merged (D-048: the report flow belongs to P8).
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
SECURITY_EVENTS = (
    "INTEGRITY_FAILED",
    "NETWORK_CHANGED",
    "SESSION_REPLACED",
    "PHONE_CHANGED",
    "IMPOSSIBLE_TRAVEL",
    "ASN_CHANGED",
)
INTERVENTION_DECISIONS_0008 = (
    "WARN",
    "FREEZE_TRANSACTIONS",
    "FREEZE_ACCOUNT",
    "BLOCK",
    "PERMANENT_RESTRICTION",
    "NO_ACTION",
)
INTERVENTION_DECISIONS = (
    "WARN",
    "FREEZE_TRANSACTIONS",
    "FREEZE_ACCOUNT",
    "BLOCK",
    "NO_ACTION",
    "RESTORE_POINTS",
    "KEEP_RESTRICTED",
)
REVOKE_REASONS_0005 = ("LOGOUT", "USER_REVOKED", "REFRESH_REUSE", "ACCOUNT_DELETED", "SUSPICIOUS")
REVOKE_REASONS = (*REVOKE_REASONS_0005, "REPLACED", "PHONE_CHANGED")

TABLES = (
    "core.user_status_events",
    "core.account_restrictions",
    "ledger.behaviour_accounts",
    "core.case_help_requests",
    "core.referral_accountability_cases",
    "core.referral_accountability_case_items",
    "core.risk_review_cases",
    "core.listing_risk_assessments",
    "core.content_reports",
    "core.false_utr_incidents",
    "ledger.account_penalty_entries",
    "core.session_security_events",
    "core.blocked_phones",
)
APPEND_ONLY = (
    "core.user_status_events",
    "core.case_help_requests",
    "core.referral_accountability_case_items",
    "core.false_utr_incidents",
    "ledger.account_penalty_entries",
    "core.listing_risk_assessments",
    "core.session_security_events",
)
# Rows that are never deleted although some columns change once.
NO_DELETE = (
    "core.account_restrictions",
    "ledger.behaviour_accounts",
    "core.referral_accountability_cases",
    "core.risk_review_cases",
    "core.content_reports",
    "core.blocked_phones",
)
VIEWS = ("ledger.account_penalty_balances",)
FUNCTIONS = (
    "core.change_user_status(uuid, text, text, text, text, text, uuid)",
    "core.guard_user_status()",
    "core.revoke_sessions_on_phone_change()",
    "core.guard_account_restriction()",
    "ledger.guard_behaviour_account()",
    "ledger.guard_behaviour_event()",
    "core.guard_case_help_request()",
    "core.guard_accountability_case()",
    "core.guard_false_utr_incident()",
    "ledger.guard_penalty_entry()",
    "core.set_order_penalty_snapshot()",
    "core.guard_risk_review_case()",
    "core.guard_content_report()",
    "core.guard_blocked_phone()",
)

SEED_ACTOR = "system:migration"
POLICIES: tuple[tuple[str, dict[str, object], str], ...] = (
    (
        "behaviour.recovery",
        # Owner D-076 item 3: +0.1 per completed purchase or verified completed sale, hard
        # maximum 10.0, the first admin restoration exactly +0.5, and a daily anti-farming
        # cap of +1.0 point per UTC day (the owner's initial engineering default).
        {
            "recovery_step_tenths": 1,
            "daily_recovery_cap_tenths": 10,
            "max_points_tenths": 100,
            "first_restore_tenths": 5,
        },
        "Behaviour recovery: +0.1 per completed purchase or sale, cap +1.0 per UTC day, "
        "maximum 10.0, first admin restoration +0.5 (owner D-076)",
    ),
    (
        "referrals.accountability",
        # PDF §0A, §21A: any 10 distinct restricted or frozen direct referrals; owner D-076
        # item 1: referrals #1-#4 all restricted or frozen.
        {
            "distinct_restricted_threshold": 10,
            "first_sequence_count": 4,
            "qualifying_statuses": ["BLOCKED", "FROZEN", "SUSPENDED"],
        },
        "Referral accountability: 10 distinct restricted referrals (PDF §21A) or referrals "
        "#1-#4 all restricted (owner D-076)",
    ),
    (
        "fraud.risk",
        # Engineering thresholds (D-077). They classify risk only: LOW/MEDIUM are signals,
        # HIGH sends a listing to admin review; nothing here punishes anyone (§40).
        {
            "price_lookback_days": 90,
            "price_min_sample": 30,
            "price_medium_z_x100": 300,
            "price_high_z_x100": 500,
            "jump_window_days": 30,
            "jump_medium_bps": 20_000,
            "jump_high_bps": 40_000,
            "signal_lookback_days": 30,
            "mediums_for_high": 2,
            "referral_burst_count": 5,
            "referral_burst_hours": 24,
            "device_cluster_accounts": 3,
            "destination_cluster_accounts": 2,
            "accumulation_window_days": 7,
            "commission_accumulation_paise": 1_000_000,
            "reward_accumulation_paise": 2_000_000,
            "payment_abuse_window_days": 30,
            "payment_abuse_help_requests": 3,
        },
        "Fraud risk classification thresholds (engineering defaults, D-077; signals only)",
    ),
)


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


def _fk(table: str, column: str, target: str, key: str = "id") -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.{key}"], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _pk(table: str, column: str = "id") -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=op.f(f"pk_{table}"))


def _uq(table: str, *columns: str) -> sa.UniqueConstraint:
    return sa.UniqueConstraint(*columns, name=op.f(f"uq_{table}_{'_'.join(columns)}"))


def _actor(table: str) -> list[object]:
    return [
        _str("actor_type", 16),
        _str("actor_id", 64),
        _ck(table, "actor_type", _in("actor_type", ("SYSTEM", "ADMIN"))),
    ]


# ---- account status and restrictions ---------------------------------------------------------
def _create_status() -> None:
    op.create_table(
        "user_status_events",
        _uuid("id"),
        _uuid("user_id"),
        _str("from_status", 24),
        _str("to_status", 24),
        _str("reason_code", 40),
        sa.Column("reason", sa.Text(), nullable=False),
        _uuid("case_ref", nullable=True),
        *_actor("user_status_events"),
        _now("created_at"),
        _pk("user_status_events"),
        _fk("user_status_events", "user_id", "core.users"),
        _ck("user_status_events", "to_status", _in("to_status", ENTERABLE_STATUSES)),
        _ck("user_status_events", "changes", "from_status <> to_status"),
        _ck("user_status_events", "reason_code", f"reason_code ~ '{CODE_FORMAT}'"),
        _ck("user_status_events", "reason", "length(btrim(reason)) BETWEEN 1 AND 2000"),
        schema="core",
    )
    op.create_index(
        "ix_user_status_events_user_id_created_at",
        "user_status_events",
        ["user_id", "created_at"],
        schema="core",
    )
    op.add_column("users", _uuid("status_event_id", nullable=True), schema="core")
    op.create_foreign_key(
        op.f("fk_users_status_event_id_user_status_events"),
        "users",
        "user_status_events",
        ["status_event_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )

    op.create_table(
        "account_restrictions",
        _uuid("id"),
        _uuid("user_id"),
        _str("source", 32),
        _str("case_type", 32, nullable=True),
        _uuid("case_id", nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        *_actor("account_restrictions"),
        _now("created_at"),
        _ts("lifted_at"),
        _str("lifted_by", 64, nullable=True),
        sa.Column("lift_reason", sa.Text(), nullable=True),
        _pk("account_restrictions"),
        _fk("account_restrictions", "user_id", "core.users"),
        _ck("account_restrictions", "source", _in("source", RESTRICTION_SOURCES)),
        _ck(
            "account_restrictions",
            "lift_complete",
            "(lifted_at IS NULL) = (lifted_by IS NULL) AND (lifted_at IS NULL) = "
            "(lift_reason IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "uq_account_restrictions_user_id_source_active",
        "account_restrictions",
        ["user_id", "source"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("lifted_at IS NULL"),
    )


# ---- behaviour -------------------------------------------------------------------------------
def _create_behaviour() -> None:
    op.create_table(
        "behaviour_accounts",
        _uuid("user_id"),
        sa.Column("points_tenths", sa.Integer(), server_default="100", nullable=False),
        _now("created_at"),
        _now("updated_at"),
        _pk("behaviour_accounts", "user_id"),
        _fk("behaviour_accounts", "user_id", "core.users"),
        # Owner D-076 item 3: hard floor 4.0, hard maximum 10.0.
        _ck("behaviour_accounts", "bounds", "points_tenths BETWEEN 40 AND 100"),
        schema="ledger",
    )
    # Every existing user gets an account at its current score (10.0 or the P6 timers' result).
    op.execute(
        """
        INSERT INTO ledger.behaviour_accounts (user_id, points_tenths)
        SELECT u.id, COALESCE((
            SELECT e.points_after_tenths FROM ledger.behaviour_events e
            WHERE e.user_id = u.id ORDER BY e.created_at DESC, e.id DESC LIMIT 1), 100)
        FROM core.users u
        """
    )
    op.create_check_constraint(
        op.f("ck_behaviour_events_bounds"),
        "behaviour_events",
        "points_before_tenths BETWEEN 40 AND 100 AND points_after_tenths BETWEEN 40 AND 100",
        schema="ledger",
    )
    op.create_index(
        "uq_behaviour_events_case_ref_admin_restore",
        "behaviour_events",
        ["case_ref"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("rule_code = 'ADMIN_RESTORE'"),
    )
    table = "admin_intervention_cases"
    op.drop_constraint(op.f(f"ck_{table}_decision"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_decision"),
        table,
        f"decision IS NULL OR {_in('decision', INTERVENTION_DECISIONS)}",
        schema="core",
    )
    op.create_table(
        "case_help_requests",
        _uuid("id"),
        _uuid("user_id"),
        _str("case_type", 32),
        _uuid("case_id"),
        _now("created_at"),
        _pk("case_help_requests"),
        _uq("case_help_requests", "case_type", "case_id"),
        _fk("case_help_requests", "user_id", "core.users"),
        _ck("case_help_requests", "case_type", _in("case_type", HELP_CASE_TYPES)),
        schema="core",
    )


# ---- referral accountability -----------------------------------------------------------------
def _create_accountability() -> None:
    op.create_table(
        "referral_accountability_cases",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("referrer_user_id"),
        _str("rule_code", 40),
        sa.Column("qualifying_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), server_default="OPEN", nullable=False),
        _str("decision", 32, nullable=True),
        sa.Column("unblock_link", sa.Boolean(), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        _str("decided_by", 32, nullable=True),
        _ts("decided_at"),
        _now("created_at"),
        _pk("referral_accountability_cases"),
        _uq("referral_accountability_cases", "public_id"),
        # One case per rule and referrer: a rule becomes true once (D-077).
        _uq("referral_accountability_cases", "referrer_user_id", "rule_code"),
        _fk("referral_accountability_cases", "referrer_user_id", "core.users"),
        _ck("referral_accountability_cases", "rule_code", _in("rule_code", ACCOUNTABILITY_RULES)),
        _ck("referral_accountability_cases", "status", "status IN ('OPEN', 'DECIDED')"),
        _ck(
            "referral_accountability_cases",
            "decision",
            f"decision IS NULL OR {_in('decision', ACCOUNTABILITY_DECISIONS)}",
        ),
        _ck(
            "referral_accountability_cases",
            "decided_iff",
            "(status = 'DECIDED') = (decision IS NOT NULL AND decided_at IS NOT NULL "
            "AND decided_by IS NOT NULL AND unblock_link IS NOT NULL)",
        ),
        schema="core",
    )
    op.create_table(
        "referral_accountability_case_items",
        _uuid("id"),
        _uuid("case_id"),
        _uuid("referral_id"),
        _uuid("referred_user_id"),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        _uuid("status_event_id"),
        sa.Column("qualifying_count_at_time", sa.Integer(), nullable=False),
        _now("created_at"),
        _pk("referral_accountability_case_items"),
        _uq("referral_accountability_case_items", "case_id", "referral_id"),
        _fk("referral_accountability_case_items", "case_id", "core.referral_accountability_cases"),
        _fk("referral_accountability_case_items", "referral_id", "core.referrals"),
        _fk("referral_accountability_case_items", "referred_user_id", "core.users"),
        _fk("referral_accountability_case_items", "status_event_id", "core.user_status_events"),
        schema="core",
    )


# ---- false UTR and penalties -----------------------------------------------------------------
def _create_penalties() -> None:
    op.create_table(
        "false_utr_incidents",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _uuid("order_id"),
        _uuid("review_case_id"),
        sa.Column("incident_no", sa.Integer(), nullable=False),
        sa.Column("attempted_amount_paise", sa.BigInteger(), nullable=False),
        _str("marked_by", 32),
        sa.Column("reason", sa.Text(), nullable=False),
        _now("created_at"),
        _pk("false_utr_incidents"),
        _uq("false_utr_incidents", "public_id"),
        _uq("false_utr_incidents", "order_id"),
        _uq("false_utr_incidents", "user_id", "incident_no"),
        _fk("false_utr_incidents", "user_id", "core.users"),
        _fk("false_utr_incidents", "order_id", "core.orders"),
        _fk("false_utr_incidents", "review_case_id", "core.payment_review_cases"),
        _ck("false_utr_incidents", "incident_no", "incident_no >= 1"),
        _ck("false_utr_incidents", "amount", "attempted_amount_paise > 0"),
        _ck("false_utr_incidents", "reason", "length(btrim(reason)) BETWEEN 1 AND 2000"),
        schema="core",
    )
    op.create_table(
        "account_penalty_entries",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("user_id"),
        _str("entry_type", 24),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        _uuid("incident_id", nullable=True),
        _uuid("reverses_entry_id", nullable=True),
        _uuid("case_id", nullable=True),
        sa.Column("basis_amount_paise", sa.BigInteger(), nullable=True),
        *_actor("account_penalty_entries"),
        sa.Column("reason", sa.Text(), nullable=False),
        _now("created_at"),
        _pk("account_penalty_entries"),
        _uq("account_penalty_entries", "public_id"),
        _uq("account_penalty_entries", "incident_id"),
        _uq("account_penalty_entries", "reverses_entry_id"),
        _fk("account_penalty_entries", "user_id", "core.users"),
        _fk("account_penalty_entries", "incident_id", "core.false_utr_incidents"),
        _fk("account_penalty_entries", "reverses_entry_id", "ledger.account_penalty_entries"),
        _fk("account_penalty_entries", "case_id", "core.risk_review_cases"),
        _ck("account_penalty_entries", "entry_type", _in("entry_type", PENALTY_ENTRY_TYPES)),
        _ck(
            "account_penalty_entries",
            "sign",
            "(entry_type = 'FALSE_UTR_PENALTY' AND amount_paise < 0) "
            "OR (entry_type IN ('SETTLEMENT', 'REVERSAL') AND amount_paise > 0)",
        ),
        _ck("account_penalty_entries", "admin_only", "actor_type = 'ADMIN'"),
        _ck("account_penalty_entries", "reason", "length(btrim(reason)) BETWEEN 1 AND 2000"),
        schema="ledger",
    )
    op.create_index(
        "ix_account_penalty_entries_user_id_created_at",
        "account_penalty_entries",
        ["user_id", "created_at"],
        schema="ledger",
    )
    op.add_column(
        "orders",
        sa.Column("outstanding_penalty_paise", sa.BigInteger(), server_default="0", nullable=False),
        schema="core",
    )
    op.create_check_constraint(
        op.f("ck_orders_outstanding_penalty"),
        "orders",
        "outstanding_penalty_paise >= 0",
        schema="core",
    )


# ---- risk, listing checks and reports --------------------------------------------------------
def _create_risk() -> None:
    table = "fraud_signals"
    op.add_column(table, _uuid("listing_id", nullable=True), schema="core")
    op.add_column(table, _uuid("product_id", nullable=True), schema="core")
    op.add_column(table, _str("dedupe_key", 200, nullable=True), schema="core")
    op.create_foreign_key(
        op.f("fk_fraud_signals_listing_id_listings"),
        table,
        "listings",
        ["listing_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )
    op.create_foreign_key(
        op.f("fk_fraud_signals_product_id_products"),
        table,
        "products",
        ["product_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )
    op.create_index(
        "uq_fraud_signals_dedupe_key",
        table,
        ["dedupe_key"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )

    op.create_table(
        "risk_review_cases",
        _uuid("id"),
        _str("public_id", 20),
        _str("subject_type", 16),
        _uuid("subject_id"),
        _str("reason_code", 40),
        _str("risk_class", 8, nullable=True),
        sa.Column("blocking", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(16), server_default="OPEN", nullable=False),
        _str("decision", 32, nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        _str("decided_by", 32, nullable=True),
        _ts("decided_at"),
        sa.Column(
            "detail", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        _now("created_at"),
        _now("updated_at"),
        _pk("risk_review_cases"),
        _uq("risk_review_cases", "public_id"),
        _ck("risk_review_cases", "subject_type", _in("subject_type", REVIEW_SUBJECTS)),
        _ck("risk_review_cases", "reason_code", f"reason_code ~ '{CODE_FORMAT}'"),
        _ck("risk_review_cases", "status", _in("status", REVIEW_STATUSES)),
        _ck(
            "risk_review_cases",
            "risk_class",
            f"risk_class IS NULL OR {_in('risk_class', RISK_CLASSES)}",
        ),
        _ck(
            "risk_review_cases",
            "closed_iff",
            "(status IN ('RESOLVED', 'REJECTED')) = (decided_at IS NOT NULL "
            "AND decided_by IS NOT NULL AND decision IS NOT NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "uq_risk_review_cases_subject_open",
        "risk_review_cases",
        ["subject_type", "subject_id", "reason_code"],
        unique=True,
        schema="core",
        postgresql_where=sa.text(_in("status", REVIEW_OPEN)),
    )

    op.create_table(
        "listing_risk_assessments",
        _uuid("id"),
        _uuid("listing_id"),
        _str("product_type", 32),
        sa.Column("price_paise", sa.BigInteger(), nullable=False),
        _str("price_anomaly", 24),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("robust_z_x100", sa.Integer(), nullable=True),
        _str("price_jump", 24),
        sa.Column("jump_ratio_bps", sa.Integer(), nullable=True),
        _str("signal_class", 8),
        _str("classification", 8),
        sa.Column("components", postgresql.JSONB(), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        _uuid("review_case_id", nullable=True),
        _now("created_at"),
        _pk("listing_risk_assessments"),
        _fk("listing_risk_assessments", "listing_id", "core.listings"),
        _fk("listing_risk_assessments", "review_case_id", "core.risk_review_cases"),
        _ck("listing_risk_assessments", "price_anomaly", _in("price_anomaly", PRICE_RESULTS)),
        _ck("listing_risk_assessments", "price_jump", _in("price_jump", JUMP_RESULTS)),
        _ck("listing_risk_assessments", "signal_class", _in("signal_class", RISK_CLASSES)),
        _ck("listing_risk_assessments", "classification", _in("classification", RISK_CLASSES)),
        schema="core",
    )
    op.create_index(
        "ix_listing_risk_assessments_listing_id",
        "listing_risk_assessments",
        ["listing_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "content_reports",
        _uuid("id"),
        _str("public_id", 20),
        _uuid("product_id"),
        _uuid("listing_id", nullable=True),
        _uuid("reporter_user_id"),
        _str("category", 32),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), server_default="OPEN", nullable=False),
        _uuid("review_case_id"),
        _now("created_at"),
        _now("updated_at"),
        _pk("content_reports"),
        _uq("content_reports", "public_id"),
        _fk("content_reports", "product_id", "core.products"),
        _fk("content_reports", "listing_id", "core.listings"),
        _fk("content_reports", "reporter_user_id", "core.users"),
        _fk("content_reports", "review_case_id", "core.risk_review_cases"),
        _ck("content_reports", "category", _in("category", REPORT_CATEGORIES)),
        _ck("content_reports", "status", _in("status", REVIEW_STATUSES)),
        _ck("content_reports", "reason", "length(btrim(reason)) BETWEEN 1 AND 2000"),
        schema="core",
    )
    # One open report per reporter and product (repeating it adds nothing).
    op.create_index(
        "uq_content_reports_reporter_product_open",
        "content_reports",
        ["reporter_user_id", "product_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text(_in("status", REVIEW_OPEN)),
    )


# ---- sessions and phones ---------------------------------------------------------------------
def _create_sessions() -> None:
    op.create_table(
        "session_security_events",
        _uuid("id"),
        _uuid("user_id"),
        _uuid("session_id", nullable=True),
        _str("event_type", 32),
        _str("from_network", 64, nullable=True),
        _str("to_network", 64, nullable=True),
        sa.Column(
            "detail", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        _now("created_at"),
        _pk("session_security_events"),
        _fk("session_security_events", "user_id", "core.users"),
        _fk("session_security_events", "session_id", "core.user_sessions"),
        _ck("session_security_events", "event_type", _in("event_type", SECURITY_EVENTS)),
        schema="core",
    )
    op.create_index(
        "ix_session_security_events_session_id",
        "session_security_events",
        ["session_id", "created_at"],
        schema="core",
    )
    table = "user_sessions"
    op.drop_constraint(op.f(f"ck_{table}_revoke_reason"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_revoke_reason"),
        table,
        _in("revoke_reason", REVOKE_REASONS),
        schema="core",
    )
    # One active session per account (owner, D-076 item 6): keep each account's newest.
    op.execute(
        """
        UPDATE core.user_sessions s SET revoked_at = now(), revoke_reason = 'REPLACED'
        WHERE s.revoked_at IS NULL AND EXISTS (
            SELECT 1 FROM core.user_sessions n
            WHERE n.user_id = s.user_id AND n.revoked_at IS NULL
              AND (n.created_at, n.id) > (s.created_at, s.id))
        """
    )
    op.create_index(
        "uq_user_sessions_user_id_active",
        table,
        ["user_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "blocked_phones",
        _uuid("id"),
        sa.Column("phone_lookup_hash", sa.LargeBinary(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _str("blocked_by", 64),
        _now("created_at"),
        _ts("lifted_at"),
        _str("lifted_by", 64, nullable=True),
        sa.Column("lift_reason", sa.Text(), nullable=True),
        _pk("blocked_phones"),
        _ck("blocked_phones", "reason", "length(btrim(reason)) BETWEEN 1 AND 2000"),
        _ck(
            "blocked_phones",
            "lift_complete",
            "(lifted_at IS NULL) = (lifted_by IS NULL) AND (lifted_at IS NULL) = "
            "(lift_reason IS NULL)",
        ),
        schema="core",
    )
    op.create_index(
        "uq_blocked_phones_phone_lookup_hash_active",
        "blocked_phones",
        ["phone_lookup_hash"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("lifted_at IS NULL"),
    )


# ---- functions and guards --------------------------------------------------------------------
CHANGE_STATUS = """
CREATE FUNCTION core.change_user_status(
    p_user_id uuid, p_to_status text, p_reason_code text, p_reason text,
    p_actor_type text, p_actor_id text, p_case_ref uuid
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_from text;
    v_event uuid := gen_random_uuid();
BEGIN
    SELECT status INTO v_from FROM core.users WHERE id = p_user_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown user' USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF v_from = p_to_status THEN
        RETURN NULL;
    END IF;
    INSERT INTO core.user_status_events (id, user_id, from_status, to_status, reason_code,
        reason, case_ref, actor_type, actor_id)
    VALUES (v_event, p_user_id, v_from, p_to_status, p_reason_code, p_reason, p_case_ref,
        p_actor_type, left(p_actor_id, 64));
    UPDATE core.users SET status = p_to_status, status_event_id = v_event, updated_at = now()
    WHERE id = p_user_id;
    RETURN v_event;
END
$$
"""

GUARD_USER_STATUS = """
CREATE FUNCTION core.guard_user_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        IF NEW.status = 'PERMANENTLY_RESTRICTED' THEN
            RAISE EXCEPTION 'there is no permanent restriction (D-076)'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status_event_id IS NOT DISTINCT FROM OLD.status_event_id OR NOT EXISTS (
            SELECT 1 FROM core.user_status_events e
            WHERE e.id = NEW.status_event_id AND e.user_id = NEW.id
              AND e.from_status = OLD.status AND e.to_status = NEW.status) THEN
            RAISE EXCEPTION 'an account status changes only with its status event'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.status_event_id IS DISTINCT FROM OLD.status_event_id THEN
        RAISE EXCEPTION 'the status event changes only with the status'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# B5 (owner D-076 item 6): a phone change revokes every session, whatever path changes it.
PHONE_CHANGE = """
CREATE FUNCTION core.revoke_sessions_on_phone_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_count integer;
BEGIN
    IF NEW.phone_lookup_hash IS NOT DISTINCT FROM OLD.phone_lookup_hash THEN
        RETURN NULL;
    END IF;
    INSERT INTO core.session_security_events (id, user_id, session_id, event_type)
    SELECT gen_random_uuid(), NEW.id, s.id, 'PHONE_CHANGED' FROM core.user_sessions s
    WHERE s.user_id = NEW.id AND s.revoked_at IS NULL;
    UPDATE core.user_sessions SET revoked_at = now(), revoke_reason = 'PHONE_CHANGED'
    WHERE user_id = NEW.id AND revoked_at IS NULL;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, resource_id,
        after_snapshot, reason)
    VALUES ('SYSTEM', 'system:phone-change', 'auth.sessions_revoked_phone_change', 'user',
        NEW.public_id, jsonb_build_object('sessions_revoked', v_count),
        'The account phone changed; every session was revoked (B5)');
    RETURN NULL;
END
$$
"""

GUARD_RESTRICTION = """
CREATE FUNCTION core.guard_account_restriction() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.lifted_at IS NOT NULL
       OR NEW.id <> OLD.id OR NEW.user_id <> OLD.user_id OR NEW.source <> OLD.source
       OR NEW.case_type IS DISTINCT FROM OLD.case_type
       OR NEW.case_id IS DISTINCT FROM OLD.case_id OR NEW.reason <> OLD.reason
       OR NEW.actor_type <> OLD.actor_type OR NEW.actor_id <> OLD.actor_id
       OR NEW.created_at <> OLD.created_at OR NEW.lifted_at IS NULL THEN
        RAISE EXCEPTION 'a restriction is only ever lifted, once'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_BEHAVIOUR_ACCOUNT = """
CREATE FUNCTION ledger.guard_behaviour_account() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.points_tenths <> 100 THEN
            RAISE EXCEPTION 'a behaviour account starts at 10.0 points'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.user_id <> OLD.user_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a behaviour account never changes owner'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Every behaviour event starts from the account's current score and moves it; the account is
# locked, so events for one user form a single chain. Only this function updates the account.
GUARD_BEHAVIOUR_EVENT = """
CREATE FUNCTION ledger.guard_behaviour_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_points integer;
BEGIN
    SELECT points_tenths INTO v_points FROM ledger.behaviour_accounts
    WHERE user_id = NEW.user_id FOR UPDATE;
    IF NOT FOUND THEN
        INSERT INTO ledger.behaviour_accounts (user_id) VALUES (NEW.user_id);
        v_points := 100;
    END IF;
    IF NEW.points_before_tenths <> v_points THEN
        RAISE EXCEPTION 'a behaviour event starts from the current score'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.rule_code IN ('RECOVERY_PURCHASE', 'RECOVERY_SALE') THEN
        IF NEW.order_id IS NULL OR NEW.points_change_tenths NOT BETWEEN 1 AND 10
           OR NOT EXISTS (
               SELECT 1 FROM core.orders o WHERE o.id = NEW.order_id AND o.status = 'COMPLETED'
                 AND ((NEW.rule_code = 'RECOVERY_PURCHASE' AND o.buyer_user_id = NEW.user_id)
                   OR (NEW.rule_code = 'RECOVERY_SALE' AND o.seller_user_id = NEW.user_id))) THEN
            RAISE EXCEPTION 'recovery needs the user''s own completed order'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.rule_code = 'ADMIN_RESTORE' THEN
        IF NEW.case_ref IS NULL OR NEW.points_change_tenths <= 0 OR NEW.actor_type <> 'ADMIN'
           OR NOT EXISTS (SELECT 1 FROM core.admin_intervention_cases c
                          WHERE c.id = NEW.case_ref AND c.user_id = NEW.user_id) THEN
            RAISE EXCEPTION 'a restoration is an admin decision on the user''s case'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.points_change_tenths > 0 THEN
        RAISE EXCEPTION 'a timer step never adds points'
            USING ERRCODE = 'check_violation';
    END IF;
    UPDATE ledger.behaviour_accounts
    SET points_tenths = NEW.points_after_tenths, updated_at = now()
    WHERE user_id = NEW.user_id;
    RETURN NEW;
END
$$
"""

GUARD_HELP_REQUEST = """
CREATE FUNCTION core.guard_case_help_request() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.case_type = 'INTERVENTION' AND NOT EXISTS (
        SELECT 1 FROM core.admin_intervention_cases
        WHERE id = NEW.case_id AND user_id = NEW.user_id AND status = 'OPEN') THEN
        RAISE EXCEPTION 'help is requested on the user''s own open case'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.case_type = 'REFERRAL_ACCOUNTABILITY' AND NOT EXISTS (
        SELECT 1 FROM core.referral_accountability_cases
        WHERE id = NEW.case_id AND referrer_user_id = NEW.user_id AND status = 'OPEN') THEN
        RAISE EXCEPTION 'help is requested on the user''s own open case'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_ACCOUNTABILITY_CASE = """
CREATE FUNCTION core.guard_accountability_case() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'OPEN' OR NEW.id <> OLD.id OR NEW.public_id <> OLD.public_id
       OR NEW.referrer_user_id <> OLD.referrer_user_id OR NEW.rule_code <> OLD.rule_code
       OR NEW.qualifying_count <> OLD.qualifying_count OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'an accountability case is decided once and never rewritten'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_FALSE_UTR = """
CREATE FUNCTION core.guard_false_utr_incident() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_buyer uuid;
    v_amount bigint;
BEGIN
    SELECT buyer_user_id, amount_paise INTO v_buyer, v_amount FROM core.orders
    WHERE id = NEW.order_id;
    IF v_buyer IS DISTINCT FROM NEW.user_id
       OR v_amount IS DISTINCT FROM NEW.attempted_amount_paise THEN
        RAISE EXCEPTION 'an incident belongs to the order''s buyer and amount'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.payment_review_cases
                   WHERE id = NEW.review_case_id AND order_id = NEW.order_id) THEN
        RAISE EXCEPTION 'an incident needs the order''s review case'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.incident_no <> (SELECT COALESCE(max(incident_no), 0) + 1
                           FROM core.false_utr_incidents WHERE user_id = NEW.user_id) THEN
        RAISE EXCEPTION 'incidents are numbered in sequence per buyer'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-076 item 4 and Q-054: a penalty comes only with the third or a later incident, on the
# buyer's admin-decided penalty case; the amount is the admin's (no formula); a settlement or
# reversal never turns the obligation into a credit.
GUARD_PENALTY = """
CREATE FUNCTION ledger.guard_penalty_entry() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_balance bigint;
    v_reversed ledger.account_penalty_entries%ROWTYPE;
BEGIN
    SELECT COALESCE(sum(amount_paise), 0) INTO v_balance
    FROM ledger.account_penalty_entries WHERE user_id = NEW.user_id;
    IF NEW.entry_type = 'FALSE_UTR_PENALTY' THEN
        IF NEW.reverses_entry_id IS NOT NULL OR NOT EXISTS (
            SELECT 1 FROM core.false_utr_incidents
            WHERE id = NEW.incident_id AND user_id = NEW.user_id AND incident_no >= 3) THEN
            RAISE EXCEPTION 'a penalty needs the buyer''s third or later incident'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM core.risk_review_cases
            WHERE id = NEW.case_id AND subject_type = 'USER' AND subject_id = NEW.user_id
              AND reason_code = 'FALSE_UTR_PENALTY') THEN
            RAISE EXCEPTION 'a penalty is decided on the buyer''s penalty case'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSIF NEW.entry_type = 'SETTLEMENT' THEN
        IF NEW.incident_id IS NOT NULL OR NEW.reverses_entry_id IS NOT NULL
           OR NEW.case_id IS NOT NULL OR v_balance + NEW.amount_paise > 0 THEN
            RAISE EXCEPTION 'a settlement covers at most the outstanding penalty'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT * INTO v_reversed FROM ledger.account_penalty_entries
        WHERE id = NEW.reverses_entry_id;
        IF NOT FOUND OR v_reversed.entry_type <> 'FALSE_UTR_PENALTY'
           OR v_reversed.user_id <> NEW.user_id OR NEW.incident_id IS NOT NULL
           OR NEW.amount_paise <> -v_reversed.amount_paise
           OR v_balance + NEW.amount_paise > 0 THEN
            RAISE EXCEPTION 'a reversal exactly undoes one outstanding penalty'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-076 item 4: an order records the buyer's outstanding penalty at creation, computed
# by the database (never the client) and never changed afterwards.
ORDER_PENALTY = """
CREATE FUNCTION core.set_order_penalty_snapshot() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.outstanding_penalty_paise := GREATEST(0, -COALESCE((
            SELECT sum(amount_paise) FROM ledger.account_penalty_entries
            WHERE user_id = NEW.buyer_user_id), 0));
    ELSIF NEW.outstanding_penalty_paise <> OLD.outstanding_penalty_paise THEN
        RAISE EXCEPTION 'an order''s penalty snapshot never changes'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_REVIEW_CASE = """
CREATE FUNCTION core.guard_risk_review_case() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    consumer_api boolean := pg_has_role(current_user, 'strading_app', 'MEMBER')
        AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER');
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF consumer_api AND NOT (NEW.subject_type = 'PRODUCT'
                                 AND NEW.reason_code = 'PRODUCT_REPORT'
                                 AND NOT NEW.blocking AND NEW.status = 'OPEN') THEN
            RAISE EXCEPTION 'the consumer API only opens non-blocking report cases'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status IN ('RESOLVED', 'REJECTED') OR NEW.id <> OLD.id
       OR NEW.public_id <> OLD.public_id OR NEW.subject_type <> OLD.subject_type
       OR NEW.subject_id <> OLD.subject_id OR NEW.reason_code <> OLD.reason_code
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a closed review case never changes; its subject never changes'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_CONTENT_REPORT = """
CREATE FUNCTION core.guard_content_report() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF EXISTS (SELECT 1 FROM core.products
                   WHERE id = NEW.product_id AND creator_user_id = NEW.reporter_user_id) THEN
            RAISE EXCEPTION 'a creator does not report their own product'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM core.risk_review_cases
                       WHERE id = NEW.review_case_id AND subject_type = 'PRODUCT'
                         AND subject_id = NEW.product_id) THEN
            RAISE EXCEPTION 'a report belongs to its product''s review case'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.status <> 'OPEN' THEN
            RAISE EXCEPTION 'a report starts OPEN' USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.status IN ('RESOLVED', 'REJECTED') OR NEW.id <> OLD.id
       OR NEW.product_id <> OLD.product_id OR NEW.reporter_user_id <> OLD.reporter_user_id
       OR NEW.category <> OLD.category OR NEW.reason <> OLD.reason
       OR NEW.review_case_id <> OLD.review_case_id OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'a report only changes status until it is closed'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

GUARD_BLOCKED_PHONE = """
CREATE FUNCTION core.guard_blocked_phone() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.lifted_at IS NOT NULL OR NEW.id <> OLD.id
       OR NEW.phone_lookup_hash <> OLD.phone_lookup_hash OR NEW.reason <> OLD.reason
       OR NEW.blocked_by <> OLD.blocked_by OR NEW.created_at <> OLD.created_at
       OR NEW.lifted_at IS NULL THEN
        RAISE EXCEPTION 'a phone block is only ever lifted, once'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

TRIGGERS = (
    ("core.users", "status_guard", "BEFORE UPDATE", "core.guard_user_status()"),
    (
        "core.users",
        "phone_change",
        "AFTER UPDATE OF phone_lookup_hash",
        "core.revoke_sessions_on_phone_change()",
    ),
    ("core.account_restrictions", "guard", "BEFORE UPDATE", "core.guard_account_restriction()"),
    (
        "ledger.behaviour_accounts",
        "guard",
        "BEFORE INSERT OR UPDATE",
        "ledger.guard_behaviour_account()",
    ),
    ("ledger.behaviour_events", "chain", "BEFORE INSERT", "ledger.guard_behaviour_event()"),
    ("core.case_help_requests", "guard", "BEFORE INSERT", "core.guard_case_help_request()"),
    (
        "core.referral_accountability_cases",
        "guard",
        "BEFORE UPDATE",
        "core.guard_accountability_case()",
    ),
    ("core.false_utr_incidents", "guard", "BEFORE INSERT", "core.guard_false_utr_incident()"),
    ("ledger.account_penalty_entries", "guard", "BEFORE INSERT", "ledger.guard_penalty_entry()"),
    (
        "core.orders",
        "penalty_snapshot",
        "BEFORE INSERT OR UPDATE OF outstanding_penalty_paise",
        "core.set_order_penalty_snapshot()",
    ),
    (
        "core.risk_review_cases",
        "guard",
        "BEFORE INSERT OR UPDATE",
        "core.guard_risk_review_case()",
    ),
    ("core.content_reports", "guard", "BEFORE INSERT OR UPDATE", "core.guard_content_report()"),
    ("core.blocked_phones", "guard", "BEFORE UPDATE", "core.guard_blocked_phone()"),
)


def _create_guards() -> None:
    for statement in (
        CHANGE_STATUS,
        GUARD_USER_STATUS,
        PHONE_CHANGE,
        GUARD_RESTRICTION,
        GUARD_BEHAVIOUR_ACCOUNT,
        GUARD_BEHAVIOUR_EVENT,
        GUARD_HELP_REQUEST,
        GUARD_ACCOUNTABILITY_CASE,
        GUARD_FALSE_UTR,
        GUARD_PENALTY,
        ORDER_PENALTY,
        GUARD_REVIEW_CASE,
        GUARD_CONTENT_REPORT,
        GUARD_BLOCKED_PHONE,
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
    op.execute(
        balance_view(
            "ledger.account_penalty_balances",
            "ledger.account_penalty_entries",
            group_by="user_id",
            amount_column="amount_paise",
        )
    )
    for view in VIEWS:
        op.execute(owned_by_migrator("VIEW", view))
        op.execute(f"REVOKE ALL ON {view} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {view} TO {APP}, {ADMIN}, {READONLY}")
    # The retired status (D-076 item 2): existing holders become FROZEN, with their event.
    op.execute(
        "SELECT core.change_user_status(id, 'FROZEN', 'STATUS_RETIRED', "
        "'PERMANENTLY_RESTRICTED is retired; every restriction is reversible (D-076)', "
        "'SYSTEM', 'system:migration', NULL) FROM core.users "
        "WHERE status = 'PERMANENTLY_RESTRICTED'"
    )


# ---- grants ----------------------------------------------------------------------------------
def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


def _grants() -> None:
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        _grant("SELECT", table, APP, ADMIN)
    # Statuses change only through the trusted function (the event is written with them).
    op.execute(f"REVOKE UPDATE (status) ON core.users FROM {ADMIN}")
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        f"core.change_user_status(uuid, text, text, text, text, text, uuid) TO {ADMIN}"
    )
    # ---- consumer API: sign-up, help requests, reports, signals and session events -------------
    for table in (
        "ledger.behaviour_accounts",
        "core.case_help_requests",
        "core.content_reports",
        "core.risk_review_cases",
        "core.session_security_events",
    ):
        _grant("INSERT", table, APP)
    _grant("INSERT", "core.fraud_signals", APP)
    # De-duplicated inserts (ON CONFLICT ... RETURNING) need only these two columns; the
    # consumer role still cannot read any signal's content (§41).
    _grant("SELECT (id, dedupe_key)", "core.fraud_signals", APP)
    # The user's own open intervention case (summary, help request); no decision details.
    _grant("SELECT (id, public_id, user_id, status)", "core.admin_intervention_cases", APP)
    # ---- admin role: workers, finalization and staff decisions ---------------------------------
    for table in (
        "core.user_status_events",
        "core.account_restrictions",
        "core.referral_accountability_cases",
        "core.referral_accountability_case_items",
        "core.false_utr_incidents",
        "ledger.account_penalty_entries",
        "core.risk_review_cases",
        "core.listing_risk_assessments",
        "core.session_security_events",
        "core.blocked_phones",
    ):
        _grant("INSERT", table, ADMIN)
    _grant("UPDATE (lifted_at, lifted_by, lift_reason)", "core.account_restrictions", ADMIN)
    _grant(
        "UPDATE (status, decision, unblock_link, decision_reason, decided_by, decided_at)",
        "core.referral_accountability_cases",
        ADMIN,
    )
    _grant(
        "UPDATE (status, risk_class, blocking, decision, decision_reason, decided_by, "
        "decided_at, detail, updated_at)",
        "core.risk_review_cases",
        ADMIN,
    )
    _grant("UPDATE (status, updated_at)", "core.content_reports", ADMIN)
    _grant("UPDATE (lifted_at, lifted_by, lift_reason)", "core.blocked_phones", ADMIN)
    for table in (
        "core.user_status_events",
        "core.account_restrictions",
        "ledger.behaviour_accounts",
        "core.referral_accountability_cases",
        "core.referral_accountability_case_items",
        "core.false_utr_incidents",
        "ledger.account_penalty_entries",
        "core.risk_review_cases",
        "core.listing_risk_assessments",
        "core.content_reports",
    ):
        _grant("SELECT", table, READONLY)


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
        bind.execute(
            sa.text(
                "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
                "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, "
                "'policy.publish', 'policy', :key, CAST(:after AS jsonb), :reason)"
            ),
            {
                "actor": SEED_ACTOR,
                "key": key,
                "after": json.dumps({"version": 1, "params": params}, sort_keys=True),
                "reason": reason,
            },
        )


def upgrade() -> None:
    _create_status()
    _create_behaviour()
    _create_accountability()
    _create_risk()  # before the penalties: a penalty links its review case
    _create_penalties()
    _create_sessions()
    _create_guards()
    _grants()
    _seed()


def downgrade() -> None:
    for table, suffix, _timing, _function in reversed(TRIGGERS):
        if table in {"core.users", "ledger.behaviour_events", "core.orders"}:
            short = table.replace(".", "_")
            op.execute(f"DROP TRIGGER IF EXISTS trg_{short}_{suffix} ON {table}")
    op.execute(f"GRANT UPDATE (status) ON core.users TO {ADMIN}")
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {view}")
    op.drop_index("uq_user_sessions_user_id_active", "user_sessions", schema="core")
    table = "user_sessions"
    op.execute(
        "UPDATE core.user_sessions SET revoke_reason = 'USER_REVOKED' "
        "WHERE revoke_reason IN ('REPLACED', 'PHONE_CHANGED')"
    )
    op.drop_constraint(op.f(f"ck_{table}_revoke_reason"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_revoke_reason"),
        table,
        _in("revoke_reason", REVOKE_REASONS_0005),
        schema="core",
    )
    op.drop_constraint(op.f("ck_orders_outstanding_penalty"), "orders", schema="core")
    op.drop_column("orders", "outstanding_penalty_paise", schema="core")
    op.drop_index("uq_fraud_signals_dedupe_key", "fraud_signals", schema="core")
    for column in ("dedupe_key", "product_id", "listing_id"):
        op.drop_column("fraud_signals", column, schema="core")
    table = "admin_intervention_cases"
    op.execute(
        "UPDATE core.admin_intervention_cases SET decision = 'NO_ACTION' "
        "WHERE decision IN ('RESTORE_POINTS', 'KEEP_RESTRICTED')"
    )
    op.drop_constraint(op.f(f"ck_{table}_decision"), table, schema="core", type_="check")
    op.create_check_constraint(
        op.f(f"ck_{table}_decision"),
        table,
        f"decision IS NULL OR {_in('decision', INTERVENTION_DECISIONS_0008)}",
        schema="core",
    )
    op.drop_index("uq_behaviour_events_case_ref_admin_restore", "behaviour_events", schema="ledger")
    op.drop_constraint(op.f("ck_behaviour_events_bounds"), "behaviour_events", schema="ledger")
    op.drop_constraint(op.f("fk_users_status_event_id_user_status_events"), "users", schema="core")
    op.drop_column("users", "status_event_id", schema="core")
    for qualified in reversed(TABLES):
        schema, name = qualified.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    # The seeded policies and their audit rows stay: both are append-only.
