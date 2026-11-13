"""The owner's bonus and milestone changes (owner decision D-124).

* **The promotional bonus is claimed by the user.** The grant (slot, amount, ``GRANTED``
  event) is still made in the transaction that accepts the final terms document (D-073,
  D-075), but it no longer writes the ``PROMOTIONAL_BONUS`` capacity credit. The app shows the
  amount with a Claim button; the trusted ``SECURITY DEFINER`` function
  ``ledger.claim_promotional_bonus`` then writes the append-only claim row
  (``ledger.promotion_grant_claims``) and the capacity credit, and, when the grant is locked at
  that moment, the matching lock entry, so the usable contribution always follows the grant
  state. A lock or unlock before the claim is an event only (``strading.promotions``).
  Existing grants already carried their credit, so each gets a claim row here.
* **Campaign terms**: 10,000 slots (the 9,000 new slots are added to the remaining count) and a
  random whole-rupee amount between ₹800 and ₹999 for new grants. Existing grants keep their
  amounts. The campaign code stays ``FIRST_1000`` (the public name).
* **Referral milestones**: A = 4 referrals → ₹400, B = 12 → ₹1,200, C = 30 → ₹3,000. Refused if
  any box was already claimed, so no claim ever disagrees with its box.
* **Message Box**: the new target type ``BONUS_RULES`` (the app opens its bonus rule book).

Revision ID: 0028_bonus_claim_rules
Revises: 0027_listing_lifetime
Create Date: 2026-11-03
"""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0028_bonus_claim_rules"
down_revision: str | None = "0027_listing_lifetime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY
SEED_ACTOR = "system:migration"
REASON = "Owner D-124: bonus claimed by the user, 10,000 slots, Rs 800-999, new milestones"

CAMPAIGN_NEW = {"total_slots": 10_000, "min_amount_paise": 80_000, "max_amount_paise": 99_900}
CAMPAIGN_OLD = {"total_slots": 1_000, "min_amount_paise": 30_000, "max_amount_paise": 50_000}
MILESTONES_NEW = (("A", 4, 40_000), ("B", 12, 120_000), ("C", 30, 300_000))
MILESTONES_OLD = (("A", 50, 350_000), ("B", 80, 600_000), ("C", 150, 1_000_000))
TARGET_TYPES_OLD = ("ORDER", "LISTING", "PRODUCT", "TICKET", "REPORT", "CASE", "REFUND", "REVIEW")
TARGET_TYPES = (*TARGET_TYPES_OLD, "BONUS_RULES")

CLAIMS = "ledger.promotion_grant_claims"
CLAIM_FUNCTION = "ledger.claim_promotional_bonus(uuid, text)"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# The grant at terms acceptance, unchanged except that it writes no capacity entry: the credit
# (and, for a grant locked at once, its lock entry) is written when the user claims it.
GRANT_BONUS = """
CREATE OR REPLACE FUNCTION ledger.claim_first_1000_bonus(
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
    v_state text := 'USABLE';
    v_cause text;
BEGIN
    SELECT * INTO v_campaign FROM core.promotion_campaigns WHERE code = 'FIRST_1000';
    IF NOT FOUND OR v_campaign.status <> 'OPEN' THEN
        RETURN;
    END IF;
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
    PERFORM pg_advisory_xact_lock(hashtextextended('promotion:FIRST_1000:' || p_user_id::text, 0));
    IF EXISTS (SELECT 1 FROM ledger.promotion_grants g
               WHERE g.campaign_id = v_campaign.id AND g.user_id = p_user_id) THEN
        RETURN;
    END IF;
    INSERT INTO core.promotion_eligibility (id, campaign_id, user_id, consent_policy_version)
    VALUES (gen_random_uuid(), v_campaign.id, p_user_id, p_consent_policy_version)
    ON CONFLICT (campaign_id, user_id) DO NOTHING;
    UPDATE core.promotion_campaigns c
    SET remaining_slots = c.remaining_slots - 1,
        status = CASE WHEN c.remaining_slots = 1 THEN 'CLOSED' ELSE 'OPEN' END,
        updated_at = now()
    WHERE c.id = v_campaign.id AND c.remaining_slots > 0
    RETURNING c.remaining_slots INTO v_remaining;
    IF NOT FOUND THEN
        RETURN;
    END IF;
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
    IF v_user.status IN ('FROZEN', 'BLOCKED', 'SUSPENDED') THEN
        v_state := 'LOCKED';
        v_cause := 'ACCOUNT_' || v_user.status;
        INSERT INTO ledger.promotion_grant_events (id, grant_id, seq_no, event_type, cause,
            actor, reason)
        VALUES (gen_random_uuid(), v_grant, 2, 'LOCKED', v_cause, left(p_actor, 64),
            'Account status ' || v_user.status || ' when the bonus was granted');
    END IF;
    RETURN QUERY SELECT v_grant, v_grant_pid, v_campaign.total_slots - v_remaining, v_amount,
        v_remaining, NULL::text, v_state, v_cause, NULL::text;
END
$$
"""

# The user's claim. The same per-grant lock as ``strading.promotions`` (lock and unlock), so a
# claim and a status change never interleave: whichever runs second sees the other's result.
CLAIM_BONUS = """
CREATE FUNCTION ledger.claim_promotional_bonus(p_user_id uuid, p_actor text)
RETURNS TABLE (o_claim_public_id text, o_grant_public_id text, o_amount_paise bigint,
               o_state text, o_claimed_at timestamptz, o_created boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_grant ledger.promotion_grants%ROWTYPE;
    v_state text;
    v_lock_event uuid;
    v_claim ledger.promotion_grant_claims%ROWTYPE;
    v_claim_id uuid := gen_random_uuid();
    v_claim_pid text := ledger.random_public_id('PBC');
BEGIN
    SELECT g.* INTO v_grant FROM ledger.promotion_grants g
    JOIN core.promotion_campaigns c ON c.id = g.campaign_id
    WHERE c.code = 'FIRST_1000' AND g.user_id = p_user_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('promotion-grant:' || v_grant.id::text, 0));
    SELECT * INTO v_claim FROM ledger.promotion_grant_claims WHERE grant_id = v_grant.id;
    SELECT state INTO v_state FROM ledger.promotion_grant_states WHERE grant_id = v_grant.id;
    IF v_claim.id IS NOT NULL THEN
        RETURN QUERY SELECT v_claim.public_id::text, v_grant.public_id::text,
            v_grant.amount_paise, v_state, v_claim.claimed_at, false;
        RETURN;
    END IF;
    IF v_state IS NULL OR v_state = 'REVOKED' THEN
        RETURN;
    END IF;
    INSERT INTO ledger.promotion_grant_claims (id, public_id, grant_id, user_id, actor)
    VALUES (v_claim_id, v_claim_pid, v_grant.id, p_user_id, left(p_actor, 64))
    RETURNING * INTO v_claim;
    PERFORM pg_advisory_xact_lock(hashtextextended('capacity:' || p_user_id::text, 0));
    INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise,
        adjustment_kind, reason, actor_type, source_type, source_ref)
    VALUES (gen_random_uuid(), ledger.random_public_id('ADJ'), p_user_id, v_grant.amount_paise,
        'DELTA', 'First-1000 promotional bonus ' || v_grant.public_id, 'SYSTEM',
        'PROMOTIONAL_BONUS', v_grant.id);
    IF v_state = 'LOCKED' THEN
        -- Locked before the claim: the lock's entry is written now, with the credit.
        SELECT id INTO v_lock_event FROM ledger.promotion_grant_events
        WHERE grant_id = v_grant.id AND event_type = 'LOCKED' ORDER BY seq_no DESC LIMIT 1;
        INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, amount_paise,
            adjustment_kind, reason, actor_type, source_type, source_ref)
        VALUES (gen_random_uuid(), ledger.random_public_id('ADJ'), p_user_id,
            -v_grant.amount_paise, 'DELTA',
            'Promotional bonus locked while the account is restricted (' || v_grant.public_id
            || ')', 'SYSTEM', 'PROMOTIONAL_BONUS_LOCK', v_lock_event);
    END IF;
    RETURN QUERY SELECT v_claim.public_id::text, v_grant.public_id::text, v_grant.amount_paise,
        v_state, v_claim.claimed_at, true;
END
$$
"""


def _create_claims() -> None:
    op.create_table(
        "promotion_grant_claims",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        sa.Column("grant_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column(
            "claimed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_promotion_grant_claims")),
        sa.UniqueConstraint("public_id", name=op.f("uq_promotion_grant_claims_public_id")),
        sa.UniqueConstraint("grant_id", name=op.f("uq_promotion_grant_claims_grant_id")),
        sa.ForeignKeyConstraint(
            ["grant_id"],
            ["ledger.promotion_grants.id"],
            name=op.f("fk_promotion_grant_claims_grant_id_promotion_grants"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_promotion_grant_claims_user_id_users")
        ),
        schema="ledger",
    )
    # Grants made before this change already carry their credit: they count as claimed.
    op.execute(
        f"INSERT INTO {CLAIMS} (id, public_id, grant_id, user_id, actor, claimed_at) "  # nosec B608 - constant values
        "SELECT gen_random_uuid(), ledger.random_public_id('PBC'), g.id, g.user_id, "
        f"'{SEED_ACTOR}', g.created_at FROM ledger.promotion_grants g "
        "WHERE EXISTS (SELECT 1 FROM ledger.resale_capacity_adjustments a "
        "WHERE a.source_type = 'PROMOTIONAL_BONUS' AND a.source_ref = g.id)"
    )
    op.execute(owned_by_migrator("TABLE", CLAIMS))
    op.execute(f"REVOKE ALL ON {CLAIMS} FROM PUBLIC")
    for statement in append_only_guard(CLAIMS):
        op.execute(statement)
    op.execute(f"GRANT SELECT ON {CLAIMS} TO {APP}, {ADMIN}, {READONLY}")
    op.execute(GRANT_BONUS)
    op.execute(CLAIM_BONUS)
    op.execute(owned_by_migrator("FUNCTION", CLAIM_FUNCTION))
    op.execute(f"REVOKE ALL ON FUNCTION {CLAIM_FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CLAIM_FUNCTION} TO {APP}")


def _campaign(terms: dict[str, int], slot_change: int) -> None:
    trigger = "trg_core_promotion_campaigns_guard"
    op.execute(f"ALTER TABLE core.promotion_campaigns DISABLE TRIGGER {trigger}")
    op.execute(
        sa.text(
            "UPDATE core.promotion_campaigns SET total_slots = :total, "
            "remaining_slots = GREATEST(remaining_slots + :change, 0), "
            "min_amount_paise = :min, max_amount_paise = :max, "
            "status = CASE WHEN remaining_slots + :change > 0 THEN 'OPEN' ELSE 'CLOSED' END, "
            "updated_at = now() WHERE code = 'FIRST_1000'"
        ).bindparams(
            total=terms["total_slots"],
            change=slot_change,
            min=terms["min_amount_paise"],
            max=terms["max_amount_paise"],
        )
    )
    op.execute(f"ALTER TABLE core.promotion_campaigns ENABLE TRIGGER {trigger}")


def _milestones(values: Sequence[tuple[str, int, int]], *, refuse_if_claimed: bool) -> None:
    if refuse_if_claimed:
        claimed = op.get_bind().execute(
            sa.text("SELECT count(*) FROM ledger.referral_milestone_claims")
        )
        if claimed.scalar_one():
            raise RuntimeError("referral milestones were already claimed; they cannot change")
    trigger = "trg_core_referral_milestones_no_update_delete"
    op.execute(f"ALTER TABLE core.referral_milestones DISABLE TRIGGER {trigger}")
    for code, required, amount in values:
        op.execute(
            sa.text(
                "UPDATE core.referral_milestones SET required_referrals = :required, "
                "amount_paise = :amount WHERE code = :code"
            ).bindparams(code=code, required=required, amount=amount)
        )
    op.execute(f"ALTER TABLE core.referral_milestones ENABLE TRIGGER {trigger}")


def _target_types(values: Sequence[str]) -> None:
    for table in ("notifications", "admin_alerts"):
        op.drop_constraint(op.f(f"ck_{table}_target"), table, schema="core", type_="check")
        op.create_check_constraint(
            op.f(f"ck_{table}_target"),
            table,
            "(target_type IS NULL) = (target_public_id IS NULL) AND (target_type IS NULL OR "
            f"{_in('target_type', values)})",
            schema="core",
        )


def _audit() -> None:
    after = {
        "campaign": CAMPAIGN_NEW,
        "milestones": [list(m) for m in MILESTONES_NEW],
        "claim_required": True,
    }
    op.get_bind().execute(
        sa.text(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, "
            "'promotion.terms_changed', 'promotion_campaign', 'FIRST_1000', "
            "CAST(:after AS jsonb), :reason)"
        ),
        {"actor": SEED_ACTOR, "after": json.dumps(after, sort_keys=True), "reason": REASON},
    )


def upgrade() -> None:
    _create_claims()
    _campaign(CAMPAIGN_NEW, CAMPAIGN_NEW["total_slots"] - CAMPAIGN_OLD["total_slots"])
    _milestones(MILESTONES_NEW, refuse_if_claimed=True)
    _target_types(TARGET_TYPES)
    _audit()


def _grant_function_0009() -> str:
    path = Path(__file__).with_name("0009_referrals_promotions_access.py")
    spec = importlib.util.spec_from_file_location("_migration_0009", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("migration 0009 is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    body: str = module.CLAIM_BONUS
    return body.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def downgrade() -> None:
    # Grants made while this revision was applied and never claimed keep no credit. The target
    # type stays allowed: Message Box rows that use it are never deleted.
    _milestones(MILESTONES_OLD, refuse_if_claimed=False)
    _campaign(CAMPAIGN_OLD, CAMPAIGN_OLD["total_slots"] - CAMPAIGN_NEW["total_slots"])
    op.execute(f"DROP FUNCTION IF EXISTS {CLAIM_FUNCTION}")
    op.execute(_grant_function_0009())
    op.drop_table("promotion_grant_claims", schema="ledger")
    # The audit row stays: the audit log is append-only.
