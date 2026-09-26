"""Identity, sessions and consent (PDF §0A, §3, §48; D-005, D-027, D-042, D-043).

Privileges follow the P2 pattern: no role may DELETE, and updates are column-level.
* ``core.users``: the consumer API may only INSERT and SELECT. It can never change a username
  (D-043) or a status. Only the admin role (P10) may update ``username``, ``status`` and
  ``updated_at``, through audited actions. Reporting cannot read the phone ciphertext or
  lookup hash.
* ``core.user_sessions``, ``core.refresh_tokens``, ``core.auth_challenges``,
  ``core.devices``: only the bookkeeping columns (last seen, step-up, revocation, rotation,
  consumption) are updatable. Token and challenge hashes are never readable by reporting.
* ``core.consent_records``: append-only (GRANTs plus the shared forbid-mutation triggers).

``citext`` (a trusted extension) gives the case-insensitive unique username.

Revision ID: 0005_identity_and_sessions
Revises: 0004_runtime_config
Create Date: 2026-09-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_grants, append_only_guard, owned_by_migrator

revision: str = "0005_identity_and_sessions"
down_revision: str | None = "0004_runtime_config"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WRITERS = f"{roles.APP}, {roles.ADMIN}"
USERNAME_PATTERN = r"^[A-Za-z][A-Za-z0-9_]{2,29}$"  # D-043
TABLES = (
    "users",
    "user_auth_identities",
    "devices",
    "user_sessions",
    "refresh_tokens",
    "auth_challenges",
    "consent_records",
)


def _uuid(name: str) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=False)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str, *, nullable: bool = True) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _fk_user(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["core.users.id"], name=op.f(f"fk_{table}_user_id_users")
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    op.create_table(
        "users",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        sa.Column("username", postgresql.CITEXT(), nullable=False),
        sa.Column("phone_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("phone_key_version", sa.SmallInteger(), nullable=False),
        sa.Column("phone_lookup_hash", sa.LargeBinary(), nullable=False),
        sa.Column("phone_hmac_key_version", sa.SmallInteger(), nullable=False),
        sa.Column("phone_last4", sa.String(length=4), nullable=False),
        sa.Column(
            "status", sa.String(length=32), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("public_id", name=op.f("uq_users_public_id")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
        sa.UniqueConstraint("phone_lookup_hash", name=op.f("uq_users_phone_lookup_hash")),
        sa.CheckConstraint(
            f"username::text ~ '{USERNAME_PATTERN}'", name=op.f("ck_users_username_format")
        ),
        sa.CheckConstraint("phone_last4 ~ '^[0-9]{4}$'", name=op.f("ck_users_phone_last4_format")),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'FROZEN', 'BLOCKED', 'SUSPENDED', 'PERMANENTLY_RESTRICTED', "
            "'DELETION_PENDING', 'DELETED')",
            name=op.f("ck_users_status"),
        ),
        schema="core",
    )

    op.create_table(
        "user_auth_identities",
        _uuid("id"),
        _uuid("user_id"),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_subject", sa.String(length=128), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_auth_identities")),
        _fk_user("user_auth_identities"),
        sa.UniqueConstraint(
            "provider",
            "provider_subject",
            name=op.f("uq_user_auth_identities_provider_provider_subject"),
        ),
        sa.CheckConstraint(
            "provider IN ('FIREBASE_PHONE')", name=op.f("ck_user_auth_identities_provider")
        ),
        schema="core",
    )
    op.create_index(
        "ix_user_auth_identities_user_id", "user_auth_identities", ["user_id"], schema="core"
    )

    op.create_table(
        "devices",
        _uuid("id"),
        _uuid("user_id"),
        sa.Column("device_fingerprint_hash", sa.LargeBinary(), nullable=False),
        sa.Column("platform", sa.String(length=16), nullable=False),
        sa.Column("app_version", sa.String(length=32), nullable=False),
        _now("first_seen_at"),
        _now("last_seen_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
        _fk_user("devices"),
        sa.UniqueConstraint(
            "user_id",
            "device_fingerprint_hash",
            name=op.f("uq_devices_user_id_device_fingerprint_hash"),
        ),
        sa.CheckConstraint("platform IN ('ANDROID')", name=op.f("ck_devices_platform")),
        schema="core",
    )

    op.create_table(
        "user_sessions",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("user_id"),
        _uuid("device_id"),
        _now("created_at"),
        _now("last_seen_at"),
        _ts("step_up_at"),
        _ts("revoked_at"),
        sa.Column("revoke_reason", sa.String(length=32), nullable=True),
        sa.Column("ip_coarse", sa.String(length=64), nullable=True),
        sa.Column("integrity_verdict", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        _fk_user("user_sessions"),
        sa.ForeignKeyConstraint(
            ["device_id"], ["core.devices.id"], name=op.f("fk_user_sessions_device_id_devices")
        ),
        sa.UniqueConstraint("public_id", name=op.f("uq_user_sessions_public_id")),
        sa.CheckConstraint(
            "revoke_reason IN ('LOGOUT', 'USER_REVOKED', 'REFRESH_REUSE', 'ACCOUNT_DELETED', "
            "'SUSPICIOUS')",
            name=op.f("ck_user_sessions_revoke_reason"),
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)",
            name=op.f("ck_user_sessions_revocation_complete"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_user_sessions_user_id_revoked_at",
        "user_sessions",
        ["user_id", "revoked_at"],
        schema="core",
    )
    op.create_index("ix_user_sessions_device_id", "user_sessions", ["device_id"], schema="core")

    op.create_table(
        "refresh_tokens",
        _uuid("id"),
        _uuid("session_id"),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        _ts("issued_at", nullable=False),
        _ts("expires_at", nullable=False),
        _ts("rotated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refresh_tokens")),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["core.user_sessions.id"],
            name=op.f("fk_refresh_tokens_session_id_user_sessions"),
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_refresh_tokens_token_hash")),
        sa.CheckConstraint(
            "expires_at > issued_at", name=op.f("ck_refresh_tokens_expiry_after_issue")
        ),
        schema="core",
    )
    op.create_index("ix_refresh_tokens_session_id", "refresh_tokens", ["session_id"], schema="core")

    op.create_table(
        "auth_challenges",
        _uuid("id"),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("secret_hash", sa.LargeBinary(), nullable=False),
        sa.Column("phone_lookup_hash", sa.LargeBinary(), nullable=False),
        sa.Column("phone_hmac_key_version", sa.SmallInteger(), nullable=False),
        sa.Column("phone_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("phone_key_version", sa.SmallInteger(), nullable=True),
        sa.Column("phone_last4", sa.String(length=4), nullable=True),
        sa.Column("provider_subject", sa.String(length=128), nullable=True),
        _now("created_at"),
        _ts("expires_at", nullable=False),
        _ts("consumed_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_challenges")),
        sa.UniqueConstraint("secret_hash", name=op.f("uq_auth_challenges_secret_hash")),
        sa.CheckConstraint(
            "kind IN ('LOGIN_NONCE', 'SIGNUP_TICKET')", name=op.f("ck_auth_challenges_kind")
        ),
        sa.CheckConstraint(
            "kind = 'LOGIN_NONCE' OR (phone_encrypted IS NOT NULL "
            "AND phone_key_version IS NOT NULL AND phone_last4 IS NOT NULL "
            "AND provider_subject IS NOT NULL)",
            name=op.f("ck_auth_challenges_signup_ticket_complete"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_auth_challenges_expires_at", "auth_challenges", ["expires_at"], schema="core"
    )

    op.create_table(
        "consent_records",
        _uuid("id"),
        _uuid("user_id"),
        sa.Column("document_type", sa.String(length=32), nullable=False),
        sa.Column("document_version", sa.String(length=32), nullable=False),
        _now("accepted_at"),
        sa.Column("ip_coarse", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_consent_records")),
        _fk_user("consent_records"),
        sa.UniqueConstraint(
            "user_id",
            "document_type",
            "document_version",
            name=op.f("uq_consent_records_user_id_document_type_document_version"),
        ),
        sa.CheckConstraint(
            "document_type IN ('TERMS', 'PRIVACY', 'BEHAVIOUR_RULES', 'SELLER_TERMS', "
            "'LICENCE_TERMS')",
            name=op.f("ck_consent_records_document_type"),
        ),
        schema="core",
    )

    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", f"core.{table}"))
        op.execute(f"REVOKE ALL ON core.{table} FROM PUBLIC")

    # users: the consumer API never updates; the admin role renames/changes status (P10).
    op.execute(f"GRANT SELECT, INSERT ON core.users TO {WRITERS}")
    op.execute(f"GRANT UPDATE (username, status, updated_at) ON core.users TO {roles.ADMIN}")
    op.execute(
        "GRANT SELECT (id, public_id, username, phone_last4, status, created_at, updated_at) "
        f"ON core.users TO {roles.READONLY}"
    )

    op.execute(f"GRANT SELECT, INSERT ON core.user_auth_identities TO {WRITERS}")
    op.execute(f"GRANT SELECT ON core.user_auth_identities TO {roles.READONLY}")

    op.execute(f"GRANT SELECT, INSERT ON core.devices TO {WRITERS}")
    op.execute(f"GRANT UPDATE (app_version, last_seen_at) ON core.devices TO {WRITERS}")
    op.execute(
        "GRANT SELECT (id, user_id, platform, app_version, first_seen_at, last_seen_at) "
        f"ON core.devices TO {roles.READONLY}"
    )

    op.execute(f"GRANT SELECT, INSERT ON core.user_sessions TO {WRITERS}")
    op.execute(
        "GRANT UPDATE (last_seen_at, step_up_at, revoked_at, revoke_reason) "
        f"ON core.user_sessions TO {WRITERS}"
    )
    op.execute(f"GRANT SELECT ON core.user_sessions TO {roles.READONLY}")

    op.execute(f"GRANT SELECT, INSERT, UPDATE (rotated_at) ON core.refresh_tokens TO {roles.APP}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE (consumed_at) ON core.auth_challenges TO {roles.APP}")

    for statement in (
        *append_only_grants("core.consent_records"),
        *append_only_guard("core.consent_records"),
    ):
        op.execute(statement)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table, schema="core")
    op.execute("DROP EXTENSION IF EXISTS citext")
