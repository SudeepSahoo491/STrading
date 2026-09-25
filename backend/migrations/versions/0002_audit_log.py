"""audit.audit_logs: append-only, SHA-256 hash-chained (PDF §67, D-008, D-025).

A BEFORE INSERT trigger (SECURITY DEFINER, owned by the migrator) takes a transaction-scoped
advisory lock, reads the current chain head and assigns ``chain_position``, ``prev_hash``,
``created_at`` (clock time) and ``row_hash``. Client-supplied values for those columns are
overwritten, so the chain cannot be forged by any writer.

``audit.compute_row_hash`` is the single definition of the hash, used by the trigger and by
the verifier. Timestamps enter the hash as epoch microseconds, so the hash does not depend on
the session time zone.

Revision ID: 0002_audit_log
Revises: 0001_roles_and_schemas
Create Date: 2026-09-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0002_audit_log"
down_revision: str | None = "0001_roles_and_schemas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Advisory-lock key reserved for the audit chain. Never reuse it elsewhere.
AUDIT_CHAIN_LOCK_KEY = 7_302_025_001

COMPUTE_HASH_SIGNATURE = (
    "audit.compute_row_hash(text, bigint, uuid, timestamptz, text, text, text, text, text, "
    "jsonb, jsonb, text, text, text, text)"
)


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("chain_position", sa.BigInteger(), nullable=False),
        sa.Column("actor_type", sa.String(length=16), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("before_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("after_snapshot", postgresql.JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("ip_coarse", sa.String(length=64), nullable=True),
        sa.Column("user_agent_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.CheckConstraint(
            "actor_type IN ('USER', 'ADMIN', 'SYSTEM')", name=op.f("ck_audit_logs_actor_type")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
        sa.UniqueConstraint("chain_position", name=op.f("uq_audit_logs_chain_position")),
        schema="audit",
    )
    op.create_index(
        "ix_audit_logs_resource", "audit_logs", ["resource_type", "resource_id"], schema="audit"
    )
    op.create_index(
        "ix_audit_logs_actor_created", "audit_logs", ["actor_id", "created_at"], schema="audit"
    )
    op.create_index(
        "ix_audit_logs_action_created", "audit_logs", ["action", "created_at"], schema="audit"
    )
    op.execute(owned_by_migrator("TABLE", "audit.audit_logs"))

    op.execute(
        "CREATE FUNCTION audit.compute_row_hash("
        "p_prev_hash text, p_position bigint, p_id uuid, p_created_at timestamptz, "
        "p_actor_type text, p_actor_id text, p_action text, p_resource_type text, "
        "p_resource_id text, p_before jsonb, p_after jsonb, p_reason text, p_request_id text, "
        "p_ip text, p_user_agent_hash text) RETURNS text LANGUAGE sql STABLE AS $$ "
        "SELECT encode(sha256(convert_to(p_prev_hash || '|' || jsonb_build_array("
        "p_position, p_id::text, (extract(epoch FROM p_created_at) * 1000000)::bigint, "
        "p_actor_type, p_actor_id, p_action, p_resource_type, p_resource_id, "
        "p_before, p_after, p_reason, p_request_id, p_ip, p_user_agent_hash)::text, "
        "'UTF8')), 'hex') $$"
    )
    op.execute(owned_by_migrator("FUNCTION", COMPUTE_HASH_SIGNATURE))

    op.execute(
        "CREATE FUNCTION audit.chain_audit_row() RETURNS trigger LANGUAGE plpgsql "  # nosec B608 - constant identifiers only, no user input
        "SECURITY DEFINER SET search_path = pg_catalog, audit AS $$ "
        "DECLARE head record; "
        "BEGIN "
        f"PERFORM pg_advisory_xact_lock({AUDIT_CHAIN_LOCK_KEY}); "
        "SELECT chain_position, row_hash INTO head FROM audit.audit_logs "
        "ORDER BY chain_position DESC LIMIT 1; "
        "IF NOT FOUND THEN NEW.chain_position := 1; NEW.prev_hash := repeat('0', 64); "
        "ELSE NEW.chain_position := head.chain_position + 1; NEW.prev_hash := head.row_hash; "
        "END IF; "
        "NEW.id := coalesce(NEW.id, gen_random_uuid()); "
        "NEW.created_at := clock_timestamp(); "
        "NEW.row_hash := audit.compute_row_hash(NEW.prev_hash, NEW.chain_position, NEW.id, "
        "NEW.created_at, NEW.actor_type, NEW.actor_id, NEW.action, NEW.resource_type, "
        "NEW.resource_id, NEW.before_snapshot, NEW.after_snapshot, NEW.reason, "
        "NEW.request_id, NEW.ip_coarse, NEW.user_agent_hash); "
        "RETURN NEW; END $$"
    )
    op.execute(owned_by_migrator("FUNCTION", "audit.chain_audit_row()"))
    op.execute("REVOKE ALL ON FUNCTION audit.chain_audit_row() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_audit_audit_logs_chain BEFORE INSERT ON audit.audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION audit.chain_audit_row()"
    )
    for statement in append_only_guard("audit.audit_logs"):
        op.execute(statement)

    # Consumer API may only append; admin API and reporting may also read.
    op.execute("REVOKE ALL ON audit.audit_logs FROM PUBLIC")
    op.execute(f"GRANT INSERT ON audit.audit_logs TO {roles.APP}")
    op.execute(f"GRANT SELECT, INSERT ON audit.audit_logs TO {roles.ADMIN}")
    op.execute(f"GRANT SELECT ON audit.audit_logs TO {roles.READONLY}")


def downgrade() -> None:
    op.drop_table("audit_logs", schema="audit")
    op.execute("DROP FUNCTION IF EXISTS audit.chain_audit_row()")
    op.execute(f"DROP FUNCTION IF EXISTS {COMPUTE_HASH_SIGNATURE}")
