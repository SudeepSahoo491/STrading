"""P11A: the Android Super Admin session (owner D-083 item 3, D-105; engineering D-106).

* **Devices** (``core.admin_devices``): a Keystore public key registered at sign-in. The private
  key never leaves the phone; a registered key is proven by a signature, never by a device ID.
  A revoked key stays revoked.
* **Session tokens** (``core.admin_session_tokens``): one row per rotation of an Android session,
  with the access and refresh tokens stored as SHA-256 hashes. Rows only ever gain a first use
  and a rotation, so reuse of a rotated token can be detected.
* ``core.admin_sessions.device_id``: required for ``ANDROID`` sessions and forbidden for ``WEB``.
  An Android session's ``token_hash`` and ``csrf_hash`` are hashes of values that were never
  issued, so such a session can never be reached through the web cookie.
* New revoke reasons ``REFRESH_REUSE`` and ``DEVICE_REVOKED``.
* New recovery status ``EXPIRED``: a recovery whose completion window has closed no longer
  blocks a new one, so a lost phone can never lock the account out for good.

The 12-hour limit is the existing ``absolute_lifetime`` CHECK of migration 0014, and the session
guard keeps ``absolute_expires_at`` fixed, so no refresh can ever extend a session.

Revision ID: 0016_android_admin_sessions
Revises: 0015_device_delivery_sessions
Create Date: 2026-11-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0016_android_admin_sessions"
down_revision: str | None = "0015_device_delivery_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAFF = roles.STAFF
OLD_REASONS = (
    "LOGOUT",
    "IDLE_TIMEOUT",
    "ABSOLUTE_TIMEOUT",
    "PASSWORD_CHANGED",
    "FACTOR_CHANGED",
    "RECOVERY",
    "SUSPENDED",
    "REVOKE_ALL",
)
NEW_REASONS = (*OLD_REASONS, "REFRESH_REUSE", "DEVICE_REVOKED")
DEVICE_REASONS = ("HOLDER_REVOKED", "RECOVERY")
LEVELS = ("STRONGBOX", "TEE", "SOFTWARE", "UNKNOWN")

GUARD_SESSION_NEW = """
CREATE OR REPLACE FUNCTION core.guard_admin_session() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL OR NEW.id <> OLD.id OR NEW.token_hash <> OLD.token_hash
       OR NEW.csrf_hash <> OLD.csrf_hash OR NEW.admin_user_id <> OLD.admin_user_id
       OR NEW.client_type <> OLD.client_type OR NEW.created_at <> OLD.created_at
       OR NEW.absolute_expires_at <> OLD.absolute_expires_at
       OR NEW.device_id IS DISTINCT FROM OLD.device_id THEN
        RAISE EXCEPTION 'admin session change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_SESSION_OLD = """
CREATE OR REPLACE FUNCTION core.guard_admin_session() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL OR NEW.id <> OLD.id OR NEW.token_hash <> OLD.token_hash
       OR NEW.csrf_hash <> OLD.csrf_hash OR NEW.admin_user_id <> OLD.admin_user_id
       OR NEW.client_type <> OLD.client_type OR NEW.created_at <> OLD.created_at
       OR NEW.absolute_expires_at <> OLD.absolute_expires_at THEN
        RAISE EXCEPTION 'admin session change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_DEVICE = """
CREATE FUNCTION core.guard_admin_device() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.revoked_at IS NOT NULL OR NEW.id <> OLD.id OR NEW.admin_user_id <> OLD.admin_user_id
       OR NEW.public_key <> OLD.public_key OR NEW.key_thumbprint <> OLD.key_thumbprint
       OR NEW.key_security_level <> OLD.key_security_level
       OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'admin device change not allowed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

GUARD_ROTATION = """
CREATE FUNCTION core.guard_admin_session_token() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.rotated_at IS NOT NULL OR NEW.id <> OLD.id OR NEW.session_id <> OLD.session_id
       OR NEW.generation <> OLD.generation OR NEW.access_hash <> OLD.access_hash
       OR NEW.refresh_hash <> OLD.refresh_hash OR NEW.issued_at <> OLD.issued_at
       OR NEW.access_expires_at <> OLD.access_expires_at
       OR (OLD.first_used_at IS NOT NULL
           AND NEW.first_used_at IS DISTINCT FROM OLD.first_used_at) THEN
        RAISE EXCEPTION 'admin session token change not allowed'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

FUNCTIONS = ("core.guard_admin_device()", "core.guard_admin_session_token()")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _replace_check(table: str, name: str, condition: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, schema="core")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, condition, schema="core")


def upgrade() -> None:
    op.create_table(
        "admin_devices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("public_id", sa.String(16), nullable=False),
        sa.Column("admin_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("key_thumbprint", sa.LargeBinary(), nullable=False),
        sa.Column("key_security_level", sa.String(12), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoke_reason", sa.String(24)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_devices")),
        sa.UniqueConstraint("public_id", name=op.f("uq_admin_devices_public_id")),
        sa.UniqueConstraint("key_thumbprint", name=op.f("uq_admin_devices_key_thumbprint")),
        sa.ForeignKeyConstraint(
            ["admin_user_id"],
            ["core.admin_users.id"],
            name=op.f("fk_admin_devices_admin_user_id_admin_users"),
        ),
        _ck("admin_devices", "public_id", "public_id ~ '^ADV-[0-9A-HJKMNP-TV-Z]{12}$'"),
        _ck("admin_devices", "key_thumbprint", "octet_length(key_thumbprint) = 32"),
        _ck("admin_devices", "public_key", "octet_length(public_key) BETWEEN 26 AND 512"),
        _ck("admin_devices", "level", _in("key_security_level", LEVELS)),
        _ck("admin_devices", "revoked", "(revoked_at IS NULL) = (revoke_reason IS NULL)"),
        _ck(
            "admin_devices",
            "revoke_reason",
            "revoke_reason IS NULL OR " + _in("revoke_reason", DEVICE_REASONS),
        ),
        schema="core",
    )
    op.create_index(
        "ix_admin_devices_admin_user_id", "admin_devices", ["admin_user_id"], schema="core"
    )
    op.add_column(
        "admin_sessions",
        sa.Column("device_id", postgresql.UUID(as_uuid=True)),
        schema="core",
    )
    op.create_foreign_key(
        op.f("fk_admin_sessions_device_id_admin_devices"),
        "admin_sessions",
        "admin_devices",
        ["device_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )
    op.create_check_constraint(
        op.f("ck_admin_sessions_device"),
        "admin_sessions",
        "(client_type = 'ANDROID') = (device_id IS NOT NULL)",
        schema="core",
    )
    op.create_index("ix_admin_sessions_device_id", "admin_sessions", ["device_id"], schema="core")
    op.create_table(
        "admin_session_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("access_hash", sa.LargeBinary(), nullable=False),
        sa.Column("refresh_hash", sa.LargeBinary(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_used_at", sa.DateTime(timezone=True)),
        sa.Column("rotated_at", sa.DateTime(timezone=True)),
        sa.Column("rotation_nonce_hash", sa.LargeBinary()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_session_tokens")),
        sa.UniqueConstraint("access_hash", name=op.f("uq_admin_session_tokens_access_hash")),
        sa.UniqueConstraint("refresh_hash", name=op.f("uq_admin_session_tokens_refresh_hash")),
        sa.UniqueConstraint(
            "session_id", "generation", name=op.f("uq_admin_session_tokens_session_generation")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["core.admin_sessions.id"],
            name=op.f("fk_admin_session_tokens_session_id_admin_sessions"),
        ),
        _ck("admin_session_tokens", "access_hash", "octet_length(access_hash) = 32"),
        _ck("admin_session_tokens", "refresh_hash", "octet_length(refresh_hash) = 32"),
        _ck("admin_session_tokens", "generation", "generation >= 1"),
        _ck(
            "admin_session_tokens",
            "access_lifetime",
            "access_expires_at > issued_at "
            "AND access_expires_at <= issued_at + interval '15 minutes'",
        ),
        _ck(
            "admin_session_tokens",
            "rotation",
            "(rotated_at IS NULL) = (rotation_nonce_hash IS NULL)",
        ),
        schema="core",
    )
    _replace_check(
        "admin_sessions",
        "revoke_reason",
        "revoke_reason IS NULL OR " + _in("revoke_reason", NEW_REASONS),
    )
    _replace_check(
        "admin_recovery_requests",
        "status",
        "status IN ('PENDING', 'CANCELLED', 'COMPLETED', 'EXPIRED')",
    )
    op.execute(GUARD_SESSION_NEW)
    for statement in (GUARD_DEVICE, GUARD_ROTATION):
        op.execute(statement)
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_core_admin_devices_guard BEFORE UPDATE ON core.admin_devices "
        "FOR EACH ROW EXECUTE FUNCTION core.guard_admin_device()"
    )
    op.execute(
        "CREATE TRIGGER trg_core_admin_session_tokens_guard BEFORE UPDATE "
        "ON core.admin_session_tokens "
        "FOR EACH ROW EXECUTE FUNCTION core.guard_admin_session_token()"
    )
    for table, columns in (
        ("core.admin_devices", "last_seen_at, revoked_at, revoke_reason"),
        ("core.admin_session_tokens", "first_used_at, rotated_at, rotation_nonce_hash"),
    ):
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {STAFF}")
        op.execute(f"GRANT UPDATE ({columns}) ON {table} TO {STAFF}")


def downgrade() -> None:
    # Android sessions and the new reasons cannot exist in the older schema: they are removed
    # from the session history and an expired recovery goes back to its closed COMPLETED-less
    # form as CANCELLED. Only rows created by this revision are touched.
    op.execute("ALTER TABLE core.admin_sessions DISABLE TRIGGER trg_core_admin_sessions_guard")
    op.execute("ALTER TABLE core.admin_recovery_requests DISABLE TRIGGER USER")
    op.execute("DELETE FROM core.admin_session_tokens")
    op.execute("DELETE FROM core.admin_sessions WHERE client_type = 'ANDROID'")
    op.execute(
        "UPDATE core.admin_recovery_requests SET status = 'CANCELLED', "
        "cancelled_at = complete_before, cancelled_by = 'system', "
        "cancel_reason = 'Completion window closed' WHERE status = 'EXPIRED'"
    )
    op.execute("ALTER TABLE core.admin_recovery_requests ENABLE TRIGGER USER")
    op.execute("ALTER TABLE core.admin_sessions ENABLE TRIGGER trg_core_admin_sessions_guard")
    _replace_check(
        "admin_recovery_requests", "status", "status IN ('PENDING', 'CANCELLED', 'COMPLETED')"
    )
    _replace_check(
        "admin_sessions",
        "revoke_reason",
        "revoke_reason IS NULL OR " + _in("revoke_reason", OLD_REASONS),
    )
    op.drop_table("admin_session_tokens", schema="core")
    op.drop_index("ix_admin_sessions_device_id", "admin_sessions", schema="core")
    op.drop_constraint(op.f("ck_admin_sessions_device"), "admin_sessions", schema="core")
    op.drop_constraint(
        op.f("fk_admin_sessions_device_id_admin_devices"), "admin_sessions", schema="core"
    )
    op.drop_column("admin_sessions", "device_id", schema="core")
    op.drop_table("admin_devices", schema="core")
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute(GUARD_SESSION_OLD)
