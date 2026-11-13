"""The owner's final P9 rules (owner decisions D-080; engineering specifics D-081).

* **Referral commission credited at once** (D-080 item 5): the P7 guards no longer require a
  7-day delay. A commission is still created ``PENDING`` and confirmed in the same finalization
  transaction, so its history and the capacity-credit guard are unchanged. ``referrals.commission``
  version 2 drops the delay (seeded with an audit row).
* **Referral milestone rewards** (D-080 item 8): ``core.referral_milestones`` (seeded, never
  changed: A = 50 referrals → ₹3,500, B = 80 → ₹6,000, C = 150 → ₹10,000) and the append-only
  ``ledger.referral_milestone_claims`` (one per user and milestone). The trusted, ``SECURITY
  DEFINER`` function ``ledger.claim_referral_milestone`` counts the caller's direct referrals with
  a ``COMPLETED`` purchase, and writes the claim and its ``REFERRAL_MILESTONE`` capacity credit.
  The consumer API may only execute it.
* **The secret SUPER_ADMIN capacity override** (D-080 item 3, resolved by the owner as Q-058):
  ``ledger.capacity_overrides`` (the hidden effect; admin role only; the other roles reach just
  the per-user total through ``ledger.capacity_override_total``) and
  ``audit.capacity_override_audit``, its own tamper-evident hash chain, readable only by the
  admin role (the SUPER_ADMIN security area). An override cannot commit without its audit
  record. No financial ledger entry, history line or general audit-log row is written.
* **Payment evidence** (D-080 item 4): ``core.evidence_ocr_results`` gains the parsed transaction
  date and time, payer and payee names, UPI IDs, masked account digits, the payee IFSC and the
  transaction status read from the screenshot.
* **Over- and underpayment** (D-080 items 6 and 7): ``core.payment_review_cases`` records the
  detected paid amount and, for an underpayment, the shortfall the buyer still has to pay (the
  consumer API may read the shortfall).

Revision ID: 0012_final_p9_rules
Revises: 0011_support_refunds_notices
Create Date: 2026-10-04
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0012_final_p9_rules"
down_revision: str | None = "0011_support_refunds_notices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY
SEED_ACTOR = "system:migration"

# Capacity sources: the 0009 lists plus the milestone credit.
CREDIT_SOURCES_0009 = (
    "SELLER_SALE_REWARD",
    "REFERRAL_COMMISSION",
    "PROMOTIONAL_BONUS",
    "PROMOTIONAL_BONUS_UNLOCK",
)
DEDUCTION_SOURCES = (
    "SELLER_OVERPAYMENT",
    "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION_REVERSAL",
    "PROMOTIONAL_BONUS_LOCK",
    "PROMOTIONAL_BONUS_REVOCATION",
)
CREDIT_SOURCES = (*CREDIT_SOURCES_0009, "REFERRAL_MILESTONE")
MILESTONES = (("A", 50, 350_000), ("B", 80, 600_000), ("C", 150, 1_000_000))
OCR_TXN_STATUSES = ("SUCCESS", "FAILED", "PENDING")
COMMISSION_V2 = {"rate_bps": 50, "max_levels": 1}

TABLES = ("core.referral_milestones", "ledger.referral_milestone_claims")
FUNCTIONS = (
    "ledger.guard_referral_milestone_claim()",
    "ledger.claim_referral_milestone(uuid, text, text)",
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# ---- immediate commission: the 0009 guards without the delay -----------------------------
GUARD_COMMISSION = """
CREATE OR REPLACE FUNCTION ledger.guard_referral_commission() RETURNS trigger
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
    RETURN NEW;
END
$$
"""

GUARD_COMMISSION_EVENT = """
CREATE OR REPLACE FUNCTION ledger.guard_referral_commission_event() RETURNS trigger
LANGUAGE plpgsql AS $$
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

# The 0009 versions, restored on downgrade.
GUARD_COMMISSION_0009 = GUARD_COMMISSION.replace(
    "    RETURN NEW;\nEND",
    "    IF NEW.confirm_after <= now() THEN\n"
    "        RAISE EXCEPTION 'a commission is confirmed only after its delay'\n"
    "            USING ERRCODE = 'check_violation';\n"
    "    END IF;\n"
    "    RETURN NEW;\nEND",
)
GUARD_COMMISSION_EVENT_0009 = GUARD_COMMISSION_EVENT.replace(
    "BEGIN\n    IF NEW.to_status = 'PENDING' THEN",
    "DECLARE\n    due timestamptz;\nBEGIN\n    IF NEW.to_status = 'PENDING' THEN",
).replace(
    "    IF NEW.to_status = 'REVERSED' AND NOT EXISTS (",
    "    IF NEW.to_status = 'CONFIRMED' THEN\n"
    "        SELECT confirm_after INTO due FROM ledger.referral_commissions\n"
    "        WHERE id = NEW.commission_id;\n"
    "        IF due > now() THEN\n"
    "            RAISE EXCEPTION 'a commission is not confirmed before its delay ends'\n"
    "                USING ERRCODE = 'check_violation';\n"
    "        END IF;\n"
    "    END IF;\n"
    "    IF NEW.to_status = 'REVERSED' AND NOT EXISTS (",
)

# ---- capacity-source guard: the 0009 rules plus the milestone credit ---------------------
_SOURCE_GUARD_BODY = """
CREATE OR REPLACE FUNCTION ledger.guard_capacity_source() RETURNS trigger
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
    {milestone}END IF;
    RETURN NEW;
END
$$
"""
_MILESTONE_BRANCH = """ELSIF NEW.source_type = 'REFERRAL_MILESTONE' THEN
        IF NOT EXISTS (
            SELECT 1 FROM ledger.referral_milestone_claims
            WHERE id = NEW.source_ref AND user_id = NEW.user_id
              AND amount_paise = NEW.amount_paise) THEN
            RAISE EXCEPTION 'a milestone credit needs its claim'
                USING ERRCODE = 'check_violation';
        END IF;
    """
GUARD_CAPACITY_SOURCE = _SOURCE_GUARD_BODY.replace("{milestone}", _MILESTONE_BRANCH)
GUARD_CAPACITY_SOURCE_0009 = _SOURCE_GUARD_BODY.replace("{milestone}", "")

# ---- referral milestones ------------------------------------------------------------------
GUARD_MILESTONE_CLAIM = """
CREATE FUNCTION ledger.guard_referral_milestone_claim() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    milestone core.referral_milestones%ROWTYPE;
BEGIN
    SELECT * INTO milestone FROM core.referral_milestones WHERE code = NEW.milestone_code;
    IF NOT FOUND OR NEW.amount_paise <> milestone.amount_paise
       OR NEW.completed_referrals < milestone.required_referrals THEN
        RAISE EXCEPTION 'a milestone claim needs its threshold and pays exactly its amount'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""

# Owner D-080 item 8: a box is claimable once its threshold of direct referrals with a
# successfully completed purchase is reached; each is claimed exactly once. Only an ACTIVE
# account may claim (a restriction freezes capacity changes, D-076 item 3). Returns no row when
# nothing is claimed (not ACTIVE, below the threshold, already claimed or an unknown box).
CLAIM_MILESTONE = """
CREATE FUNCTION ledger.claim_referral_milestone(p_user_id uuid, p_code text, p_actor text)
RETURNS TABLE (o_claim_public_id text, o_amount_paise bigint, o_completed integer,
               o_adjustment_public_id text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_milestone core.referral_milestones%ROWTYPE;
    v_status text;
    v_completed integer;
    v_claim uuid := gen_random_uuid();
    v_claim_pid text := ledger.random_public_id('RMC');
    v_adjustment_pid text := ledger.random_public_id('ADJ');
BEGIN
    SELECT * INTO v_milestone FROM core.referral_milestones WHERE code = p_code;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT status INTO v_status FROM core.users WHERE id = p_user_id FOR SHARE;
    IF v_status IS DISTINCT FROM 'ACTIVE' THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended('referral_milestone:' || p_user_id::text || ':' || p_code, 0));
    IF EXISTS (SELECT 1 FROM ledger.referral_milestone_claims
               WHERE user_id = p_user_id AND milestone_code = p_code) THEN
        RETURN;
    END IF;
    SELECT count(*) INTO v_completed FROM core.referrals r
    WHERE r.referrer_user_id = p_user_id AND EXISTS (
        SELECT 1 FROM core.orders o
        WHERE o.buyer_user_id = r.referred_user_id AND o.status = 'COMPLETED');
    IF v_completed < v_milestone.required_referrals THEN
        RETURN;
    END IF;
    INSERT INTO ledger.referral_milestone_claims (id, public_id, user_id, milestone_code,
        completed_referrals, amount_paise, actor)
    VALUES (v_claim, v_claim_pid, p_user_id, p_code, v_completed, v_milestone.amount_paise,
        left(p_actor, 64));
    -- The same per-user capacity lock as the application (listings.capacity).
    PERFORM pg_advisory_xact_lock(hashtextextended('capacity:' || p_user_id::text, 0));
    INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise,
        adjustment_kind, reason, actor_type, source_type, source_ref)
    VALUES (gen_random_uuid(), v_adjustment_pid, p_user_id, v_milestone.amount_paise, 'DELTA',
        'Referral milestone ' || p_code || ' (' || v_claim_pid || ')', 'SYSTEM',
        'REFERRAL_MILESTONE', v_claim);
    RETURN QUERY SELECT v_claim_pid, v_milestone.amount_paise, v_completed, v_adjustment_pid;
END
$$
"""


def _capacity_sources(positive: Sequence[str], negative: Sequence[str]) -> None:
    table = "resale_capacity_adjustments"
    op.drop_constraint(op.f(f"ck_{table}_source_sign"), table, schema="ledger", type_="check")
    op.drop_constraint(op.f(f"ck_{table}_source_type"), table, schema="ledger", type_="check")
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


def _create_tables() -> None:
    op.create_table(
        "referral_milestones",
        sa.Column("code", sa.String(length=4), nullable=False),
        sa.Column("required_referrals", sa.Integer(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_referral_milestones")),
        sa.CheckConstraint("required_referrals > 0", name=op.f("ck_referral_milestones_required")),
        sa.CheckConstraint("amount_paise > 0", name=op.f("ck_referral_milestones_amount")),
        schema="core",
    )
    op.create_table(
        "referral_milestone_claims",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("public_id", sa.String(length=20), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("milestone_code", sa.String(length=4), nullable=False),
        sa.Column("completed_referrals", sa.Integer(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_referral_milestone_claims")),
        sa.UniqueConstraint("public_id", name=op.f("uq_referral_milestone_claims_public_id")),
        sa.UniqueConstraint(
            "user_id",
            "milestone_code",
            name=op.f("uq_referral_milestone_claims_user_id_milestone_code"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["core.users.id"],
            name=op.f("fk_referral_milestone_claims_user_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["milestone_code"],
            ["core.referral_milestones.code"],
            name=op.f("fk_referral_milestone_claims_milestone_code_referral_milestones"),
        ),
        sa.CheckConstraint("amount_paise > 0", name=op.f("ck_referral_milestone_claims_amount")),
        schema="ledger",
    )


def _alter_existing() -> None:
    columns = (
        sa.Column("txn_date", sa.Date(), nullable=True),
        sa.Column("txn_time", sa.Time(), nullable=True),
        sa.Column("datetime_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("payer_name", sa.String(length=120), nullable=True),
        sa.Column("payer_name_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("payer_vpa", sa.String(length=255), nullable=True),
        sa.Column("payer_account_last4", sa.String(length=4), nullable=True),
        sa.Column("payer_identifier_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("payee_name", sa.String(length=120), nullable=True),
        sa.Column("payee_name_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("payee_vpa", sa.String(length=255), nullable=True),
        sa.Column("payee_account_last4", sa.String(length=4), nullable=True),
        sa.Column("payee_ifsc", sa.String(length=11), nullable=True),
        sa.Column("payee_identifier_confidence", sa.SmallInteger(), nullable=True),
        sa.Column("transaction_status", sa.String(length=16), nullable=True),
        sa.Column("transaction_status_confidence", sa.SmallInteger(), nullable=True),
    )
    for column in columns:
        op.add_column("evidence_ocr_results", column, schema="core")
    op.create_check_constraint(
        op.f("ck_evidence_ocr_results_transaction_status"),
        "evidence_ocr_results",
        f"transaction_status IS NULL OR {_in('transaction_status', OCR_TXN_STATUSES)}",
        schema="core",
    )
    op.add_column(
        "payment_review_cases",
        sa.Column("detected_paid_amount_paise", sa.BigInteger(), nullable=True),
        schema="core",
    )
    op.add_column(
        "payment_review_cases",
        sa.Column("payment_shortfall_paise", sa.BigInteger(), nullable=True),
        schema="core",
    )
    op.create_check_constraint(
        op.f("ck_payment_review_cases_amounts"),
        "payment_review_cases",
        "(detected_paid_amount_paise IS NULL OR detected_paid_amount_paise > 0) AND "
        "(payment_shortfall_paise IS NULL OR payment_shortfall_paise > 0)",
        schema="core",
    )


def _guards_and_grants() -> None:
    op.execute(GUARD_COMMISSION)
    op.execute(GUARD_COMMISSION_EVENT)
    op.execute(GUARD_CAPACITY_SOURCE)
    for statement in (GUARD_MILESTONE_CLAIM, CLAIM_MILESTONE):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER trg_ledger_referral_milestone_claims_guard BEFORE INSERT ON "
        "ledger.referral_milestone_claims FOR EACH ROW EXECUTE FUNCTION "
        "ledger.guard_referral_milestone_claim()"
    )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    for table in ("core.referral_milestones", "ledger.referral_milestone_claims"):
        for statement in append_only_guard(table):
            op.execute(statement)
        op.execute(f"GRANT SELECT ON {table} TO {APP}, {ADMIN}, {READONLY}")
    # The claim: EXECUTE only; the function (owned by the migrator) writes.
    op.execute(
        f"GRANT EXECUTE ON FUNCTION ledger.claim_referral_milestone(uuid, text, text) TO {APP}"
    )
    # The buyer sees what is still to pay after an underpayment (D-080 item 7).
    op.execute(f"GRANT SELECT (payment_shortfall_paise) ON core.payment_review_cases TO {APP}")
    op.execute(
        "GRANT UPDATE (detected_paid_amount_paise, payment_shortfall_paise) ON "
        f"core.payment_review_cases TO {ADMIN}"
    )


def _seed() -> None:
    bind = op.get_bind()
    for code, required, amount in MILESTONES:
        bind.execute(
            sa.text(
                "INSERT INTO core.referral_milestones (code, required_referrals, amount_paise) "
                "VALUES (:code, :required, :amount)"
            ),
            {"code": code, "required": required, "amount": amount},
        )
    latest = bind.execute(
        sa.text(
            "SELECT max(version) FROM core.policy_versions "
            "WHERE policy_key = 'referrals.commission'"
        )
    ).scalar()
    if latest != 1:
        return  # never over a version an operator published
    reason = "Referral commission credited when the purchase completes, no delay (owner D-080)"
    bind.execute(
        sa.text(
            "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
            "approved_by, reason) VALUES ('referrals.commission', 2, CAST(:params AS jsonb), "
            "now(), :actor, :reason)"
        ),
        {
            "params": json.dumps(COMMISSION_V2, sort_keys=True),
            "actor": SEED_ACTOR,
            "reason": reason,
        },
    )
    bind.execute(
        sa.text(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, 'policy.publish', "
            "'policy', 'referrals.commission', CAST(:after AS jsonb), :reason)"
        ),
        {
            "actor": SEED_ACTOR,
            "after": json.dumps({"version": 2, "params": COMMISSION_V2}, sort_keys=True),
            "reason": reason,
        },
    )


# ---- the secret SUPER_ADMIN capacity override (owner D-080 item 3, resolved Q-058) -----------
# Kept apart from every financial ledger. ``ledger.capacity_overrides`` holds the effect (hidden:
# only the admin role reads it; the consumer and reporting roles reach just the per-user total
# through ``ledger.capacity_override_total``). ``audit.capacity_override_audit`` is its own
# tamper-evident hash chain, readable only by the admin role (the SUPER_ADMIN security area), not
# the general audit log that reporting reads. A deferred constraint trigger makes an override
# without its audit record impossible to commit.
OVERRIDE_KINDS = ("DELTA", "SET_TO_TARGET")
OVERRIDE_TABLES = ("ledger.capacity_overrides", "audit.capacity_override_audit")
OVERRIDE_HASH_SIGNATURE = (
    "audit.compute_override_hash(text, bigint, uuid, timestamptz, uuid, text, text, uuid, text, "
    "bigint, bigint, bigint, text, text)"
)
OVERRIDE_FUNCTIONS = (
    "ledger.capacity_override_total(uuid)",
    OVERRIDE_HASH_SIGNATURE,
    "audit.chain_override_audit()",
    "ledger.require_override_audit()",
)

OVERRIDE_TOTAL = """
CREATE FUNCTION ledger.capacity_override_total(p_user_id uuid) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
SELECT COALESCE(sum(amount_paise), 0)::bigint FROM ledger.capacity_overrides
WHERE user_id = p_user_id
$$
"""

OVERRIDE_HASH = """
CREATE FUNCTION audit.compute_override_hash(
    p_prev_hash text, p_position bigint, p_id uuid, p_created_at timestamptz,
    p_override_id uuid, p_override_public_id text, p_actor text, p_user_id uuid,
    p_user_public_id text, p_previous bigint, p_new bigint, p_amount bigint, p_kind text,
    p_reason text
) RETURNS text LANGUAGE sql STABLE AS $$
SELECT encode(sha256(convert_to(p_prev_hash || '|' || jsonb_build_array(
    p_position, p_id::text, (extract(epoch FROM p_created_at) * 1000000)::bigint,
    p_override_id::text, p_override_public_id, p_actor, p_user_id::text, p_user_public_id,
    p_previous, p_new, p_amount, p_kind, p_reason)::text, 'UTF8')), 'hex')
$$
"""

# Every audit row must repeat its override exactly; the chain fields are set here, never by
# the caller.
CHAIN_OVERRIDE_AUDIT = """
CREATE FUNCTION audit.chain_override_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    head record;
    o ledger.capacity_overrides%ROWTYPE;
BEGIN
    SELECT * INTO o FROM ledger.capacity_overrides WHERE id = NEW.override_id;
    IF NOT FOUND OR o.public_id <> NEW.override_public_id OR o.staff_id <> NEW.actor_staff_id
       OR o.user_id <> NEW.target_user_id OR o.previous_total_paise <> NEW.previous_total_paise
       OR o.new_total_paise <> NEW.new_total_paise OR o.amount_paise <> NEW.amount_paise
       OR o.kind <> NEW.kind OR o.reason <> NEW.reason THEN
        RAISE EXCEPTION 'an override audit record repeats its override exactly'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(7302025080);  -- the override chain, apart from the audit log
    SELECT chain_position, row_hash INTO head FROM audit.capacity_override_audit
    ORDER BY chain_position DESC LIMIT 1;
    IF NOT FOUND THEN
        NEW.chain_position := 1;
        NEW.prev_hash := repeat('0', 64);
    ELSE
        NEW.chain_position := head.chain_position + 1;
        NEW.prev_hash := head.row_hash;
    END IF;
    NEW.id := coalesce(NEW.id, gen_random_uuid());
    NEW.created_at := clock_timestamp();
    NEW.row_hash := audit.compute_override_hash(NEW.prev_hash, NEW.chain_position, NEW.id,
        NEW.created_at, NEW.override_id, NEW.override_public_id, NEW.actor_staff_id,
        NEW.target_user_id, NEW.target_user_public_id, NEW.previous_total_paise,
        NEW.new_total_paise, NEW.amount_paise, NEW.kind, NEW.reason);
    RETURN NEW;
END
$$
"""

REQUIRE_OVERRIDE_AUDIT = """
CREATE FUNCTION ledger.require_override_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM audit.capacity_override_audit
                   WHERE override_id = NEW.id) THEN
        RAISE EXCEPTION 'a capacity override needs its security audit record'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END
$$
"""


def _ts_now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _create_override() -> None:
    op.create_table(
        "capacity_overrides",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("public_id", sa.String(length=20), nullable=False),
        sa.Column("request_key", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("previous_total_paise", sa.BigInteger(), nullable=False),
        sa.Column("new_total_paise", sa.BigInteger(), nullable=False),
        sa.Column("staff_id", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _ts_now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capacity_overrides")),
        sa.UniqueConstraint("public_id", name=op.f("uq_capacity_overrides_public_id")),
        sa.UniqueConstraint("request_key", name=op.f("uq_capacity_overrides_request_key")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_capacity_overrides_user_id_users")
        ),
        sa.CheckConstraint(_in("kind", OVERRIDE_KINDS), name=op.f("ck_capacity_overrides_kind")),
        sa.CheckConstraint("amount_paise <> 0", name=op.f("ck_capacity_overrides_amount")),
        sa.CheckConstraint(
            "new_total_paise = previous_total_paise + amount_paise",
            name=op.f("ck_capacity_overrides_totals"),
        ),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 2000", name=op.f("ck_capacity_overrides_reason")
        ),
        schema="ledger",
    )
    op.create_index(
        "ix_capacity_overrides_user_id", "capacity_overrides", ["user_id"], schema="ledger"
    )
    op.create_table(
        "capacity_override_audit",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("chain_position", sa.BigInteger(), nullable=False),
        sa.Column("override_id", sa.UUID(), nullable=False),
        sa.Column("override_public_id", sa.String(length=20), nullable=False),
        sa.Column("actor_staff_id", sa.String(length=32), nullable=False),
        sa.Column("target_user_id", sa.UUID(), nullable=False),
        sa.Column("target_user_public_id", sa.String(length=20), nullable=False),
        sa.Column("previous_total_paise", sa.BigInteger(), nullable=False),
        sa.Column("new_total_paise", sa.BigInteger(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _ts_now("created_at"),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capacity_override_audit")),
        sa.UniqueConstraint(
            "chain_position", name=op.f("uq_capacity_override_audit_chain_position")
        ),
        sa.UniqueConstraint("override_id", name=op.f("uq_capacity_override_audit_override_id")),
        sa.ForeignKeyConstraint(
            ["override_id"],
            ["ledger.capacity_overrides.id"],
            name=op.f("fk_capacity_override_audit_override_id_capacity_overrides"),
        ),
        schema="audit",
    )
    for statement in (OVERRIDE_TOTAL, OVERRIDE_HASH, CHAIN_OVERRIDE_AUDIT, REQUIRE_OVERRIDE_AUDIT):
        op.execute(statement)
    op.execute(
        "CREATE TRIGGER trg_audit_capacity_override_audit_chain BEFORE INSERT ON "
        "audit.capacity_override_audit FOR EACH ROW EXECUTE FUNCTION audit.chain_override_audit()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_ledger_capacity_overrides_audited AFTER INSERT ON "
        "ledger.capacity_overrides DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION ledger.require_override_audit()"
    )
    for function in OVERRIDE_FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in OVERRIDE_TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        for statement in append_only_guard(table):
            op.execute(statement)
        # The admin role only (the SUPER_ADMIN panel); never the consumer or reporting roles.
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {ADMIN}")
    op.execute(f"GRANT EXECUTE ON FUNCTION {OVERRIDE_HASH_SIGNATURE} TO {ADMIN}")
    op.execute(f"GRANT EXECUTE ON FUNCTION ledger.capacity_override_total(uuid) TO {APP}, {ADMIN}")


def _drop_override() -> None:
    for qualified in reversed(OVERRIDE_TABLES):
        schema, name = qualified.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(OVERRIDE_FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")


def upgrade() -> None:
    _create_tables()
    _capacity_sources(CREDIT_SOURCES, DEDUCTION_SOURCES)
    _alter_existing()
    _guards_and_grants()
    _create_override()
    _seed()


def downgrade() -> None:
    _drop_override()
    op.execute(GUARD_CAPACITY_SOURCE_0009)
    op.execute(GUARD_COMMISSION_0009)
    op.execute(GUARD_COMMISSION_EVENT_0009)
    _capacity_sources(CREDIT_SOURCES_0009, DEDUCTION_SOURCES)
    op.drop_constraint(
        op.f("ck_payment_review_cases_amounts"),
        "payment_review_cases",
        schema="core",
        type_="check",
    )
    op.drop_column("payment_review_cases", "payment_shortfall_paise", schema="core")
    op.drop_column("payment_review_cases", "detected_paid_amount_paise", schema="core")
    op.drop_constraint(
        op.f("ck_evidence_ocr_results_transaction_status"),
        "evidence_ocr_results",
        schema="core",
        type_="check",
    )
    for name in (
        "transaction_status_confidence",
        "transaction_status",
        "payee_identifier_confidence",
        "payee_ifsc",
        "payee_account_last4",
        "payee_vpa",
        "payee_name_confidence",
        "payee_name",
        "payer_identifier_confidence",
        "payer_account_last4",
        "payer_vpa",
        "payer_name_confidence",
        "payer_name",
        "datetime_confidence",
        "txn_time",
        "txn_date",
    ):
        op.drop_column("evidence_ocr_results", name, schema="core")
    op.execute("DROP FUNCTION IF EXISTS ledger.claim_referral_milestone(uuid, text, text)")
    for qualified in reversed(TABLES):
        schema, name = qualified.split(".")
        op.drop_table(name, schema=schema)
    op.execute("DROP FUNCTION IF EXISTS ledger.guard_referral_milestone_claim()")
    # The seeded policy version and its audit row stay: both are append-only.
