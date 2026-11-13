"""ops.idempotency_keys (PDF §57) and ops.outbox_events (PDF §58, D-033).

Privileges are column-level where rows are updated: writers may only record the stored
response on an idempotency key, and only the dispatch bookkeeping columns on an outbox event.
Neither the request fingerprint nor an event payload can ever be rewritten. Reporting gets no
access to idempotency rows, because stored responses may contain personal data.

Revision ID: 0003_ops_idempotency_outbox
Revises: 0002_audit_log
Create Date: 2026-09-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0003_ops_idempotency_outbox"
down_revision: str | None = "0002_audit_log"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WRITERS = f"{roles.APP}, {roles.ADMIN}"


def upgrade() -> None:
    op.create_table(
        "idempotency_keys",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("response_status", sa.SmallInteger(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_idempotency_keys")),
        sa.UniqueConstraint(
            "principal_id",
            "endpoint",
            "idempotency_key",
            name=op.f("uq_idempotency_keys_principal_id_endpoint_idempotency_key"),
        ),
        schema="ops",
    )
    op.create_index(
        "ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"], schema="ops"
    )
    op.execute(owned_by_migrator("TABLE", "ops.idempotency_keys"))
    op.execute("REVOKE ALL ON ops.idempotency_keys FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON ops.idempotency_keys TO {WRITERS}")
    op.execute(
        "GRANT UPDATE (response_status, response_body, completed_at) "
        f"ON ops.idempotency_keys TO {WRITERS}"
    )

    op.create_table(
        "outbox_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_events")),
        schema="ops",
    )
    op.create_index(
        "ix_outbox_events_pending",
        "outbox_events",
        ["created_at", "id"],
        schema="ops",
        postgresql_where=sa.text("dispatched_at IS NULL"),
    )
    op.execute(owned_by_migrator("TABLE", "ops.outbox_events"))
    op.execute("REVOKE ALL ON ops.outbox_events FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON ops.outbox_events TO {WRITERS}")
    op.execute(
        f"GRANT UPDATE (dispatched_at, attempts, last_error) ON ops.outbox_events TO {WRITERS}"
    )
    op.execute(f"GRANT SELECT ON ops.outbox_events TO {roles.READONLY}")


def downgrade() -> None:
    op.drop_table("outbox_events", schema="ops")
    op.drop_table("idempotency_keys", schema="ops")
