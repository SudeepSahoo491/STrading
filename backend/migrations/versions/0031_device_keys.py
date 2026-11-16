"""Hardware-backed device keys (owner decision D-139, Q-064 option C).

* ``core.device_attestation_challenges``: single-use challenges for Key Attestation, stored as
  hashes only, per installation, consumed exactly once.
* ``core.device_keys``: one verified, attested EC P-256 public key per installation with the
  facts the attestation proved (security levels, boot state, patch level, the chain's serial
  numbers for later revocation sweeps). Keys expire and are re-attested; revocation is recorded,
  never deleted.
* ``core.user_sessions.device_key_id``: the key a session must prove possession of.

The consumer API role inserts challenges and keys, consumes challenges, binds a key to a user,
touches ``last_used_at`` and revokes keys; it never updates anything else. Reporting reads the
non-secret columns (there are no secrets: public keys only).

Revision ID: 0031_device_keys
Revises: 0029_customer_credentials
Create Date: 2026-11-16

Note: the customer-website branch adds ``0030_web_password_recovery`` on the same parent.
Whichever merges second re-points its ``down_revision`` to the other (one line).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0031_device_keys"
down_revision: str | None = "0029_customer_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY
WRITERS = f"{APP}, {ADMIN}"


def upgrade() -> None:
    op.create_table(
        "device_attestation_challenges",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("installation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("challenge_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_attestation_challenges")),
        sa.UniqueConstraint(
            "challenge_hash", name=op.f("uq_device_attestation_challenges_challenge_hash")
        ),
        schema="core",
    )
    op.create_index(
        "ix_device_attestation_challenges_installation",
        "device_attestation_challenges",
        ["installation_id", "expires_at"],
        schema="core",
    )
    op.execute(owned_by_migrator("TABLE", "core.device_attestation_challenges"))
    op.execute("REVOKE ALL ON core.device_attestation_challenges FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE (consumed_at) ON core.device_attestation_challenges TO {APP}"
    )

    op.create_table(
        "device_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("installation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("public_key_spki", sa.LargeBinary(), nullable=False),
        sa.Column("attestation_version", sa.Integer(), nullable=False),
        sa.Column("attestation_security_level", sa.SmallInteger(), nullable=False),
        sa.Column("keymint_security_level", sa.SmallInteger(), nullable=False),
        sa.Column("verified_boot_state", sa.SmallInteger(), nullable=False),
        sa.Column("device_locked", sa.Boolean(), nullable=False),
        sa.Column("os_patch_level", sa.Integer(), nullable=False),
        sa.Column("chain_serials", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("root_kind", sa.String(length=16), nullable=False),
        sa.Column(
            "verified_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.String(length=32), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_device_keys")),
        sa.UniqueConstraint("key_id", name=op.f("uq_device_keys_key_id")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_device_keys_user_id_users")
        ),
        sa.CheckConstraint(
            "revoke_reason IS NULL OR revoke_reason IN "
            "('ROTATED', 'STATUS_LIST', 'EXPIRED', 'USER_REVOKED', 'ADMIN')",
            name=op.f("ck_device_keys_revoke_reason"),
        ),
        sa.CheckConstraint(
            "(revoked_at IS NULL) = (revoke_reason IS NULL)",
            name=op.f("ck_device_keys_revocation_complete"),
        ),
        sa.CheckConstraint(
            "root_kind IN ('RSA_FACTORY', 'EC_CA1')", name=op.f("ck_device_keys_root_kind")
        ),
        sa.CheckConstraint(
            "attestation_security_level IN (1, 2)", name=op.f("ck_device_keys_attestation_level")
        ),
        sa.CheckConstraint(
            "keymint_security_level IN (1, 2)", name=op.f("ck_device_keys_keymint_level")
        ),
        schema="core",
    )
    op.create_index(
        "ix_device_keys_installation_id", "device_keys", ["installation_id"], schema="core"
    )
    op.create_index("ix_device_keys_user_id", "device_keys", ["user_id"], schema="core")
    op.create_index(
        "uq_device_keys_installation_active",
        "device_keys",
        ["installation_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.execute(owned_by_migrator("TABLE", "core.device_keys"))
    op.execute("REVOKE ALL ON core.device_keys FROM PUBLIC")
    op.execute(f"GRANT SELECT, INSERT ON core.device_keys TO {APP}")
    op.execute(
        "GRANT UPDATE (user_id, last_used_at, revoked_at, revoke_reason) "
        f"ON core.device_keys TO {APP}"
    )
    # The admin API and the jobs worker revoke keys (status-list sweeps, account actions).
    op.execute(f"GRANT SELECT ON core.device_keys TO {ADMIN}")
    op.execute(f"GRANT UPDATE (revoked_at, revoke_reason) ON core.device_keys TO {ADMIN}")
    op.execute(
        "GRANT SELECT (id, key_id, installation_id, user_id, attestation_version, "
        "attestation_security_level, keymint_security_level, verified_boot_state, device_locked, "
        "os_patch_level, root_kind, verified_at, expires_at, last_used_at, revoked_at, "
        f"revoke_reason) ON core.device_keys TO {READONLY}"
    )

    op.add_column(
        "user_sessions",
        sa.Column("device_key_id", postgresql.UUID(as_uuid=True), nullable=True),
        schema="core",
    )
    op.create_foreign_key(
        op.f("fk_user_sessions_device_key_id_device_keys"),
        "user_sessions",
        "device_keys",
        ["device_key_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )
    op.create_index(
        "ix_user_sessions_device_key_id", "user_sessions", ["device_key_id"], schema="core"
    )
    # Sessions are inserted with their key; the column is never updated afterwards, so the
    # existing column-level UPDATE grant (0005) stays as it is.


def downgrade() -> None:
    op.drop_index("ix_user_sessions_device_key_id", table_name="user_sessions", schema="core")
    op.drop_constraint(
        op.f("fk_user_sessions_device_key_id_device_keys"),
        "user_sessions",
        schema="core",
        type_="foreignkey",
    )
    op.drop_column("user_sessions", "device_key_id", schema="core")
    op.drop_index("uq_device_keys_installation_active", table_name="device_keys", schema="core")
    op.drop_index("ix_device_keys_user_id", table_name="device_keys", schema="core")
    op.drop_index("ix_device_keys_installation_id", table_name="device_keys", schema="core")
    op.drop_table("device_keys", schema="core")
    op.drop_index(
        "ix_device_attestation_challenges_installation",
        table_name="device_attestation_challenges",
        schema="core",
    )
    op.drop_table("device_attestation_challenges", schema="core")
