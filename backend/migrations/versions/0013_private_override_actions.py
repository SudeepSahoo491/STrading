"""The private SUPER_ADMIN balance override: delta only, hide/unhide and revoke/reinstate
(owner clarification 2026-10-04, D-084; resolves Q-059 with D-083 item 2).

* **Delta only.** ``ledger.capacity_overrides`` accepts only ``DELTA`` rows from now on (a
  positive or negative amount); ``SET_TO_TARGET`` is no longer allowed for the private override
  (the recorded Method 1 adjustment keeps it, D-039).
* **Actions.** ``audit.capacity_override_actions`` records every later action on an override:
  ``HIDE`` and ``UNHIDE`` (its visibility in the Private Balance Overrides list) and ``REVOKE`` and
  ``REINSTATE`` (its operational effect). Append-only for every role, in its own tamper-evident
  SHA-256 hash chain assigned by a trigger, which also allows only a valid change of state
  (hide a visible record, unhide a hidden one, revoke an active override, reinstate a revoked
  one). The override and its security record never change; nothing is ever deleted.
* **Effect.** ``ledger.capacity_override_total`` adds only overrides whose latest effect action
  is not ``REVOKE``. Hiding changes visibility only, never the effect.

Revision ID: 0013_private_override_actions
Revises: 0012_final_p9_rules
Create Date: 2026-10-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0013_private_override_actions"
down_revision: str | None = "0012_final_p9_rules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN = roles.ADMIN
ACTIONS = ("HIDE", "UNHIDE", "REVOKE", "REINSTATE")
TABLE = "audit.capacity_override_actions"
HASH_SIGNATURE = (
    "audit.compute_override_action_hash(text, bigint, uuid, timestamptz, uuid, uuid, text, text, "
    "text, text)"
)
FUNCTIONS = (HASH_SIGNATURE, "audit.chain_override_action()")

ACTION_HASH = """
CREATE FUNCTION audit.compute_override_action_hash(
    p_prev_hash text, p_position bigint, p_id uuid, p_created_at timestamptz,
    p_request_key uuid, p_override_id uuid, p_override_public_id text, p_action text,
    p_actor text, p_reason text
) RETURNS text LANGUAGE sql STABLE AS $$
SELECT encode(sha256(convert_to(p_prev_hash || '|' || jsonb_build_array(
    p_position, p_id::text, (extract(epoch FROM p_created_at) * 1000000)::bigint,
    p_request_key::text, p_override_id::text, p_override_public_id, p_action, p_actor,
    p_reason)::text, 'UTF8')), 'hex')
$$
"""

# The chain fields are set here, never by the caller; the action must be a valid change of
# state, judged under the chain lock so concurrent actions are serialized.
CHAIN_ACTION = """
CREATE FUNCTION audit.chain_override_action() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    head record;
    latest text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM ledger.capacity_overrides
                   WHERE id = NEW.override_id AND public_id = NEW.override_public_id) THEN
        RAISE EXCEPTION 'an override action names an existing override'
            USING ERRCODE = 'check_violation';
    END IF;
    PERFORM pg_advisory_xact_lock(7302025081);  -- the override action chain
    IF NEW.action IN ('HIDE', 'UNHIDE') THEN
        SELECT action INTO latest FROM audit.capacity_override_actions
        WHERE override_id = NEW.override_id AND action IN ('HIDE', 'UNHIDE')
        ORDER BY chain_position DESC LIMIT 1;
        IF (NEW.action = 'HIDE' AND latest IS NOT DISTINCT FROM 'HIDE')
           OR (NEW.action = 'UNHIDE' AND latest IS DISTINCT FROM 'HIDE') THEN
            RAISE EXCEPTION 'override action not allowed in its current state'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT action INTO latest FROM audit.capacity_override_actions
        WHERE override_id = NEW.override_id AND action IN ('REVOKE', 'REINSTATE')
        ORDER BY chain_position DESC LIMIT 1;
        IF (NEW.action = 'REVOKE' AND latest IS NOT DISTINCT FROM 'REVOKE')
           OR (NEW.action = 'REINSTATE' AND latest IS DISTINCT FROM 'REVOKE') THEN
            RAISE EXCEPTION 'override action not allowed in its current state'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    SELECT chain_position, row_hash INTO head FROM audit.capacity_override_actions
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
    NEW.row_hash := audit.compute_override_action_hash(NEW.prev_hash, NEW.chain_position,
        NEW.id, NEW.created_at, NEW.request_key, NEW.override_id, NEW.override_public_id,
        NEW.action, NEW.actor_staff_id, NEW.reason);
    RETURN NEW;
END
$$
"""

TOTAL_0013 = """
CREATE OR REPLACE FUNCTION ledger.capacity_override_total(p_user_id uuid) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
SELECT COALESCE(sum(o.amount_paise), 0)::bigint FROM ledger.capacity_overrides o
WHERE o.user_id = p_user_id
  AND COALESCE((SELECT a.action FROM audit.capacity_override_actions a
                WHERE a.override_id = o.id AND a.action IN ('REVOKE', 'REINSTATE')
                ORDER BY a.chain_position DESC LIMIT 1), 'REINSTATE') <> 'REVOKE'
$$
"""

TOTAL_0012 = """
CREATE OR REPLACE FUNCTION ledger.capacity_override_total(p_user_id uuid) RETURNS bigint
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
SELECT COALESCE(sum(amount_paise), 0)::bigint FROM ledger.capacity_overrides
WHERE user_id = p_user_id
$$
"""


def upgrade() -> None:
    # NOT VALID: the table is append-only, so the rule applies to every new override.
    op.execute(
        "ALTER TABLE ledger.capacity_overrides ADD CONSTRAINT ck_capacity_overrides_delta_only "
        "CHECK (kind = 'DELTA') NOT VALID"
    )
    op.create_table(
        "capacity_override_actions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("chain_position", sa.BigInteger(), nullable=False),
        sa.Column("request_key", sa.UUID(), nullable=False),
        sa.Column("override_id", sa.UUID(), nullable=False),
        sa.Column("override_public_id", sa.String(length=20), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("actor_staff_id", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_capacity_override_actions")),
        sa.UniqueConstraint(
            "chain_position", name=op.f("uq_capacity_override_actions_chain_position")
        ),
        sa.UniqueConstraint("request_key", name=op.f("uq_capacity_override_actions_request_key")),
        sa.ForeignKeyConstraint(
            ["override_id"],
            ["ledger.capacity_overrides.id"],
            name=op.f("fk_capacity_override_actions_override_id_capacity_overrides"),
        ),
        sa.CheckConstraint(
            "action IN (" + ", ".join(f"'{a}'" for a in ACTIONS) + ")",
            name=op.f("ck_capacity_override_actions_action"),
        ),
        sa.CheckConstraint(
            "char_length(reason) BETWEEN 1 AND 2000",
            name=op.f("ck_capacity_override_actions_reason"),
        ),
        schema="audit",
    )
    op.create_index(
        "ix_capacity_override_actions_override_id",
        "capacity_override_actions",
        ["override_id"],
        schema="audit",
    )
    op.execute(ACTION_HASH)
    op.execute(CHAIN_ACTION)
    op.execute(
        "CREATE TRIGGER trg_audit_capacity_override_actions_chain BEFORE INSERT ON "
        f"{TABLE} FOR EACH ROW EXECUTE FUNCTION audit.chain_override_action()"
    )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    op.execute(owned_by_migrator("TABLE", TABLE))
    op.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC")
    for statement in append_only_guard(TABLE):
        op.execute(statement)
    # The admin role only (the SUPER_ADMIN panel); never the consumer or reporting roles.
    op.execute(f"GRANT SELECT, INSERT ON {TABLE} TO {ADMIN}")
    op.execute(f"GRANT EXECUTE ON FUNCTION {HASH_SIGNATURE} TO {ADMIN}")
    # CREATE OR REPLACE keeps the function's owner and its EXECUTE grants.
    op.execute(TOTAL_0013)


def downgrade() -> None:
    op.execute(TOTAL_0012)
    op.drop_table("capacity_override_actions", schema="audit")
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(
        "ALTER TABLE ledger.capacity_overrides DROP CONSTRAINT ck_capacity_overrides_delta_only"
    )
