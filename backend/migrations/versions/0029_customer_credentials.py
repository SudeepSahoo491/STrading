"""Customer website passwords (owner D-131 as amended by D-133).

* ``core.user_passwords``: one Argon2id hash per customer who registered on the website. The
  consumer API role may insert and update it; reporting sees only when a password was set,
  never the hash; the admin and staff roles cannot read it at all.

Website registration proves the phone with Google/Firebase Phone Authentication, exactly like
the app, so accounts keep the ``FIREBASE_PHONE`` identity and their Firebase UID: no new identity
provider, no change to existing rows, accounts or Firebase records. Nothing here touches staff
(Super Admin) tables.

Revision ID: 0029_customer_credentials
Revises: 0028_bonus_claim_rules
Create Date: 2026-11-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0029_customer_credentials"
down_revision: str | None = "0028_bonus_claim_rules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, READONLY = roles.APP, roles.READONLY


def upgrade() -> None:
    op.create_table(
        "user_passwords",
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("algorithm", sa.String(length=16), server_default="argon2id", nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_user_passwords")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_user_passwords_user_id_users")
        ),
        sa.CheckConstraint("algorithm = 'argon2id'", name=op.f("ck_user_passwords_algorithm")),
        sa.CheckConstraint(
            "source IN ('REGISTRATION', 'ENROLMENT', 'CHANGE')",
            name=op.f("ck_user_passwords_source"),
        ),
        sa.CheckConstraint(
            "length(password_hash) BETWEEN 32 AND 512", name=op.f("ck_user_passwords_hash_length")
        ),
        schema="core",
    )
    op.execute(owned_by_migrator("TABLE", "core.user_passwords"))
    op.execute("REVOKE ALL ON core.user_passwords FROM PUBLIC")
    # The hash is readable only by the consumer API, which verifies it. Reporting sees when a
    # password was set, never the hash; the admin API has no access.
    op.execute(f"GRANT SELECT, INSERT ON core.user_passwords TO {APP}")
    op.execute(f"GRANT UPDATE (password_hash, source, updated_at) ON core.user_passwords TO {APP}")
    op.execute(
        f"GRANT SELECT (user_id, source, set_at, updated_at) ON core.user_passwords TO {READONLY}"
    )


def downgrade() -> None:
    # Never drop customers' credentials to make a downgrade fit: refuse instead.
    in_use = op.get_bind().execute(sa.text("SELECT count(*) FROM core.user_passwords")).scalar_one()
    if in_use:
        raise RuntimeError("Customer passwords exist; this revision cannot be undone.")
    op.drop_table("user_passwords", schema="core")
