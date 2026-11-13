"""Device delivery of purchased files, server-copy retention and persistent sessions
(owner decision D-099, superseding D-071's online-only viewing and D-042's 30-day lifetime).

* **Persistent sessions.** ``core.refresh_tokens.expires_at`` becomes nullable: NULL means the
  refresh token has no time-based expiry. Tokens still rotate on every refresh, a rotated
  token presented again still revokes the whole session (D-042), and logout, revocation and
  the other security events still end it.
* **Device delivery** (``core.owned_item_deliveries``, append-only): one row per clean original
  file the buyer's app has received, verified against the recorded SHA-256 and committed to
  its encrypted store. Written by the consumer API only after a content session for that item
  was issued to the same user and session; a unique index makes a repeated confirmation
  change nothing. An owned item is delivered when every clean original of its version has a
  row; after that the API refuses a new content session for it (the buyer opens the local copy).
* **Access events** gain ``DELIVERY_CONFIRMED``, ``DELIVERY_REJECTED`` and ``REDELIVERY_DENIED``.
* **Retention of the server copy** (``core.product_file_retention_events``, append-only; the
  product file row never changes): a ``DELETE_FAILED`` row per failed attempt (attempt number
  and a fixed error code) and at most one ``DELETED`` row. A guard refuses any event for a
  preview (previews are always kept) and anything after the deletion. The order-jobs retention
  pass (``strading_admin``) writes it; the consumer API reads it so a deleted original is never
  offered.

Revision ID: 0015_device_delivery_sessions
Revises: 0014_staff_identity
Create Date: 2026-10-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0015_device_delivery_sessions"
down_revision: str | None = "0014_staff_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY
OLD_EVENTS = "'OPEN_SESSION_ISSUED', 'OPEN_DENIED', 'CONTENT_SERVED', 'SYNC'"
NEW_EVENTS = f"{OLD_EVENTS}, 'DELIVERY_CONFIRMED', 'DELIVERY_REJECTED', 'REDELIVERY_DENIED'"

GUARD_RETENTION = """
CREATE FUNCTION core.guard_product_file_retention() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM core.product_files
                   WHERE id = NEW.product_file_id AND role = 'ORIGINAL') THEN
        RAISE EXCEPTION 'only an original file has a retention history; previews are kept'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM core.product_file_retention_events
               WHERE product_file_id = NEW.product_file_id AND event_type = 'DELETED') THEN
        RAISE EXCEPTION 'the server copy was already deleted'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    # ---- persistent sessions -----------------------------------------------------------
    op.drop_constraint(
        op.f("ck_refresh_tokens_expiry_after_issue"), "refresh_tokens", schema="core"
    )
    op.alter_column("refresh_tokens", "expires_at", nullable=True, schema="core")
    op.create_check_constraint(
        op.f("ck_refresh_tokens_expiry_after_issue"),
        "refresh_tokens",
        "expires_at IS NULL OR expires_at > issued_at",
        schema="core",
    )

    # ---- access events -----------------------------------------------------------------
    op.drop_constraint(
        op.f("ck_owned_item_access_events_event_type"), "owned_item_access_events", schema="core"
    )
    op.create_check_constraint(
        op.f("ck_owned_item_access_events_event_type"),
        "owned_item_access_events",
        f"event_type IN ({NEW_EVENTS})",
        schema="core",
    )

    # ---- device delivery ---------------------------------------------------------------
    op.create_table(
        "owned_item_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owned_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_owned_item_deliveries_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["owned_item_id"],
            ["core.owned_items.id"],
            name=op.f("fk_owned_item_deliveries_owned_item_id_owned_items"),
        ),
        sa.ForeignKeyConstraint(
            ["product_file_id"],
            ["core.product_files.id"],
            name=op.f("fk_owned_item_deliveries_product_file_id_product_files"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_owned_item_deliveries_user_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["user_session_id"],
            ["core.user_sessions.id"],
            name=op.f("fk_owned_item_deliveries_user_session_id_user_sessions"),
        ),
        sa.ForeignKeyConstraint(
            ["content_session_id"],
            ["core.content_sessions.id"],
            name=op.f("fk_owned_item_deliveries_content_session_id_content_sessions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_owned_item_deliveries")),
        schema="core",
    )
    op.create_index(
        "uq_owned_item_deliveries_owned_item_id_product_file_id",
        "owned_item_deliveries",
        ["owned_item_id", "product_file_id"],
        unique=True,
        schema="core",
    )
    table = "core.owned_item_deliveries"
    op.execute(owned_by_migrator("TABLE", table))
    op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP}")
    op.execute(f"GRANT SELECT ON {table} TO {ADMIN}, {READONLY}")
    for statement in append_only_guard(table):
        op.execute(statement)

    # ---- retention of the server copy --------------------------------------------------
    op.create_table(
        "product_file_retention_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("error", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('DELETED', 'DELETE_FAILED')",
            name=op.f("ck_product_file_retention_events_event_type"),
        ),
        sa.CheckConstraint(
            "attempt_no >= 1", name=op.f("ck_product_file_retention_events_attempt_positive")
        ),
        sa.CheckConstraint(
            "(event_type = 'DELETE_FAILED') = (error IS NOT NULL)",
            name=op.f("ck_product_file_retention_events_failure_has_error"),
        ),
        sa.ForeignKeyConstraint(
            ["product_file_id"],
            ["core.product_files.id"],
            name=op.f("fk_product_file_retention_events_product_file_id_product_files"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_file_retention_events")),
        schema="core",
    )
    op.create_index(
        "uq_product_file_retention_events_deleted",
        "product_file_retention_events",
        ["product_file_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("event_type = 'DELETED'"),
    )
    op.create_index(
        "ix_product_file_retention_events_product_file_id_created_at",
        "product_file_retention_events",
        ["product_file_id", "created_at"],
        schema="core",
    )
    table = "core.product_file_retention_events"
    op.execute(owned_by_migrator("TABLE", table))
    op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON {table} TO {ADMIN}")
    op.execute(f"GRANT SELECT ON {table} TO {APP}, {READONLY}")
    for statement in append_only_guard(table):
        op.execute(statement)
    op.execute(GUARD_RETENTION)
    op.execute(owned_by_migrator("FUNCTION", "core.guard_product_file_retention()"))
    op.execute(
        "CREATE TRIGGER trg_core_product_file_retention_events_guard BEFORE INSERT ON "
        f"{table} FOR EACH ROW EXECUTE FUNCTION core.guard_product_file_retention()"
    )


def downgrade() -> None:
    op.drop_table("product_file_retention_events", schema="core")
    op.execute("DROP FUNCTION core.guard_product_file_retention()")
    op.drop_table("owned_item_deliveries", schema="core")
    op.drop_constraint(
        op.f("ck_owned_item_access_events_event_type"), "owned_item_access_events", schema="core"
    )
    op.create_check_constraint(
        op.f("ck_owned_item_access_events_event_type"),
        "owned_item_access_events",
        f"event_type IN ({OLD_EVENTS})",
        schema="core",
    )
    op.drop_constraint(
        op.f("ck_refresh_tokens_expiry_after_issue"), "refresh_tokens", schema="core"
    )
    op.execute("DELETE FROM core.refresh_tokens WHERE expires_at IS NULL")
    op.alter_column("refresh_tokens", "expires_at", nullable=False, schema="core")
    op.create_check_constraint(
        op.f("ck_refresh_tokens_expiry_after_issue"),
        "refresh_tokens",
        "expires_at > issued_at",
        schema="core",
    )
