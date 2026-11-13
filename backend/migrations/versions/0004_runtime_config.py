"""core.feature_flags, core.remote_configs, core.policy_versions (PDF §39, §89; D-032).

All three are append-only and versioned: a change is a new row (version + 1) with the actor
and a reason, written together with an audit entry by ``strading.runtime_config``. The
``*_current`` views expose the latest version already in effect.

The consumer API may only read configuration. Only the admin API writes it (P10 adds the
authorization, step-up and approvals on top).

Seeds (§0A, §12, A-004, A-005):
* FEATURE_FLAG_POOLED_RESALE_CAPACITY = false
* FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER = false
* resale_capacity.model = "ITEM_BOUND"

Revision ID: 0004_runtime_config
Revises: 0003_ops_idempotency_outbox
Create Date: 2026-09-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0004_runtime_config"
down_revision: str | None = "0003_ops_idempotency_outbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_ACTOR = "system:migration"
TABLES = ("core.feature_flags", "core.remote_configs", "core.policy_versions")
VIEWS = (
    "core.feature_flags_current",
    "core.remote_configs_current",
    "core.policy_versions_current",
)


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "feature_flags",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("value", sa.Boolean(), nullable=False),
        sa.Column("changed_by", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("legal_approval_ref", sa.String(length=128), nullable=True),
        _created_at(),
        sa.CheckConstraint("version >= 1", name=op.f("ck_feature_flags_version_positive")),
        sa.CheckConstraint(
            "key ~ '^[A-Z][A-Z0-9_]{2,63}$'", name=op.f("ck_feature_flags_key_format")
        ),
        sa.PrimaryKeyConstraint("key", "version", name=op.f("pk_feature_flags")),
        schema="core",
    )
    op.create_table(
        "remote_configs",
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column("config_class", sa.String(length=16), nullable=False),
        sa.Column("changed_by", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column(
            "effective_from",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        _created_at(),
        sa.CheckConstraint("version >= 1", name=op.f("ck_remote_configs_version_positive")),
        sa.CheckConstraint(
            "key ~ '^[a-z][a-z0-9_.]{2,127}$'", name=op.f("ck_remote_configs_key_format")
        ),
        sa.CheckConstraint(
            "config_class IN ('PUBLIC_UI', 'ECONOMIC', 'SECURITY')",
            name=op.f("ck_remote_configs_config_class"),
        ),
        sa.PrimaryKeyConstraint("key", "version", name=op.f("pk_remote_configs")),
        schema="core",
    )
    op.create_table(
        "policy_versions",
        sa.Column("policy_key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _created_at(),
        sa.CheckConstraint("version >= 1", name=op.f("ck_policy_versions_version_positive")),
        sa.CheckConstraint(
            "policy_key ~ '^[a-z][a-z0-9_.]{2,63}$'",
            name=op.f("ck_policy_versions_policy_key_format"),
        ),
        sa.PrimaryKeyConstraint("policy_key", "version", name=op.f("pk_policy_versions")),
        schema="core",
    )

    op.execute(
        "CREATE VIEW core.feature_flags_current AS "
        "SELECT DISTINCT ON (key) key, version, value, changed_by, reason, "
        "legal_approval_ref, created_at FROM core.feature_flags ORDER BY key, version DESC"
    )
    op.execute(
        "CREATE VIEW core.remote_configs_current AS "
        "SELECT DISTINCT ON (key) key, version, value, config_class, changed_by, reason, "
        "effective_from, created_at FROM core.remote_configs WHERE effective_from <= now() "
        "ORDER BY key, version DESC"
    )
    op.execute(
        "CREATE VIEW core.policy_versions_current AS "
        "SELECT DISTINCT ON (policy_key) policy_key, version, params, effective_from, "
        "approved_by, reason, created_at FROM core.policy_versions "
        "WHERE effective_from <= now() ORDER BY policy_key, version DESC"
    )

    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        for statement in append_only_guard(table):
            op.execute(statement)
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {table} TO {roles.APP}, {roles.READONLY}")
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {roles.ADMIN}")
    for view in VIEWS:
        op.execute(owned_by_migrator("VIEW", view))
        op.execute(f"REVOKE ALL ON {view} FROM PUBLIC")
        op.execute(f"GRANT SELECT ON {view} TO {roles.APP}, {roles.ADMIN}, {roles.READONLY}")

    reason = "Initial safe default (PDF §0A, §12; assumptions A-004, A-005)"
    for flag in ("FEATURE_FLAG_POOLED_RESALE_CAPACITY", "FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER"):
        op.execute(
            "INSERT INTO core.feature_flags (key, version, value, changed_by, reason) "  # nosec B608 - constant identifiers only, no user input
            f"VALUES ('{flag}', 1, false, '{SEED_ACTOR}', '{reason}')"
        )
        op.execute(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "  # nosec B608 - constant identifiers only, no user input
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', "
            f"'{SEED_ACTOR}', 'feature_flag.set', 'feature_flag', '{flag}', "
            f"'{{\"version\": 1, \"value\": false}}', '{reason}')"
        )
    op.execute(
        "INSERT INTO core.remote_configs (key, version, value, config_class, changed_by, reason) "  # nosec B608 - constant identifiers only, no user input
        f"VALUES ('resale_capacity.model', 1, '\"ITEM_BOUND\"', 'ECONOMIC', '{SEED_ACTOR}', "
        f"'{reason}')"
    )
    op.execute(
        "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, resource_id, "  # nosec B608 - constant identifiers only, no user input
        f"after_snapshot, reason) VALUES ('SYSTEM', '{SEED_ACTOR}', 'remote_config.set', "
        "'remote_config', 'resale_capacity.model', "
        f'\'{{"version": 1, "value": "ITEM_BOUND"}}\', \'{reason}\')'
    )


def downgrade() -> None:
    for view in reversed(VIEWS):
        op.execute(f"DROP VIEW IF EXISTS {view}")
    op.drop_table("policy_versions", schema="core")
    op.drop_table("remote_configs", schema="core")
    op.drop_table("feature_flags", schema="core")
    # Audit rows written by the seed stay: the audit log is append-only by design.
