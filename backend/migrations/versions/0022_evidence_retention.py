"""D-118: payment screenshots leave storage 12 hours after their order ended, staff may cancel a
listing when an upheld report blocks its product.

Revision ID: 0022_evidence_retention
Revises: 0021_drop_ocr_alternative
Create Date: 2026-11-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0022_evidence_retention"
down_revision: str | None = "0021_drop_ocr_alternative"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY
RETENTION_HOURS = 12


def upgrade() -> None:
    op.create_table(
        "evidence_retention_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("evidence_file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("attempt_no", sa.SmallInteger(), nullable=False),
        sa.Column("error", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('DELETED', 'DELETE_FAILED')",
            name=op.f("ck_evidence_retention_events_event_type"),
        ),
        sa.CheckConstraint(
            "attempt_no >= 1", name=op.f("ck_evidence_retention_events_attempt_positive")
        ),
        sa.CheckConstraint(
            "(event_type = 'DELETE_FAILED') = (error IS NOT NULL)",
            name=op.f("ck_evidence_retention_events_failure_has_error"),
        ),
        sa.ForeignKeyConstraint(
            ["evidence_file_id"],
            ["core.evidence_files.id"],
            name=op.f("fk_evidence_retention_events_evidence_file_id_evidence_files"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidence_retention_events")),
        schema="core",
    )
    op.create_index(
        "uq_evidence_retention_events_deleted",
        "evidence_retention_events",
        ["evidence_file_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("event_type = 'DELETED'"),
    )
    op.create_index(
        "ix_evidence_retention_events_evidence_file_id",
        "evidence_retention_events",
        ["evidence_file_id"],
        schema="core",
    )
    table = "core.evidence_retention_events"
    op.execute(owned_by_migrator("TABLE", table))
    op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON {table} TO {ADMIN}")
    op.execute(f"GRANT SELECT ON {table} TO {APP}, {READONLY}")
    for statement in append_only_guard(table):
        op.execute(statement)
    op.execute(f"GRANT UPDATE (cancelled_at) ON core.listings TO {ADMIN}")
    op.execute(
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "  # nosec B608 - constant values
        "approved_by, reason) VALUES ('evidence.retention', 1, "
        f"'{{\"delete_after_hours\": {RETENTION_HOURS}}}'::jsonb, now(), 'owner', "
        "'Payment screenshots are deleted 12 hours after the order ended (D-118)') "
        "ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    # The policy row stays: core.policy_versions is append-only.
    op.execute(f"REVOKE UPDATE (cancelled_at) ON core.listings FROM {ADMIN}")
    op.drop_table("evidence_retention_events", schema="core")
