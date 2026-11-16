"""Website password recovery by phone code, with a recovery hold (owner decision Q-072).

* ``core.user_passwords.source`` may now be ``PHONE_RECOVERY``: the hash was replaced through the
  website's phone-code recovery.
* ``core.account_recovery_holds``: one append-only row per recovery. While ``hold_until`` is in
  the future the account's high-risk controls (its payment destinations) cannot be changed. Rows
  are never updated or deleted; the consumer API may only read and add them.

Additive only: no existing row changes, nothing is dropped, staff tables are untouched.

Revision ID: 0030_web_password_recovery
Revises: 0029_customer_credentials
Create Date: 2026-11-15
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0030_web_password_recovery"
down_revision: str | None = "0029_customer_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, READONLY = roles.APP, roles.READONLY


def upgrade() -> None:
    op.drop_constraint(op.f("ck_user_passwords_source"), "user_passwords", schema="core")
    op.create_check_constraint(
        op.f("ck_user_passwords_source"),
        "user_passwords",
        "source IN ('REGISTRATION', 'ENROLMENT', 'CHANGE', 'PHONE_RECOVERY')",
        schema="core",
    )

    op.create_table(
        "account_recovery_holds",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("hold_until", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_account_recovery_holds")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["core.users.id"], name=op.f("fk_account_recovery_holds_user_id_users")
        ),
        sa.CheckConstraint(
            "method IN ('WEBSITE_PHONE_OTP')", name=op.f("ck_account_recovery_holds_method")
        ),
        sa.CheckConstraint(
            "hold_until > started_at", name=op.f("ck_account_recovery_holds_hold_after_start")
        ),
        schema="core",
    )
    op.create_index(
        "ix_account_recovery_holds_user_id_hold_until",
        "account_recovery_holds",
        ["user_id", "hold_until"],
        schema="core",
    )
    op.execute(owned_by_migrator("TABLE", "core.account_recovery_holds"))
    op.execute("REVOKE ALL ON core.account_recovery_holds FROM PUBLIC")
    # Append-only: the consumer API reads and adds holds, never changes or removes one.
    op.execute(f"GRANT SELECT, INSERT ON core.account_recovery_holds TO {APP}")
    op.execute(f"GRANT SELECT ON core.account_recovery_holds TO {READONLY}")


def downgrade() -> None:
    # Never drop the recovery trail or rewrite recovered passwords to make a downgrade fit.
    bind = op.get_bind()
    holds = bind.execute(sa.text("SELECT count(*) FROM core.account_recovery_holds")).scalar_one()
    recovered = bind.execute(
        sa.text("SELECT count(*) FROM core.user_passwords WHERE source = 'PHONE_RECOVERY'")
    ).scalar_one()
    if holds or recovered:
        raise RuntimeError("Recoveries exist; this revision cannot be undone.")
    op.drop_index(
        "ix_account_recovery_holds_user_id_hold_until",
        table_name="account_recovery_holds",
        schema="core",
    )
    op.drop_table("account_recovery_holds", schema="core")
    op.drop_constraint(op.f("ck_user_passwords_source"), "user_passwords", schema="core")
    op.create_check_constraint(
        op.f("ck_user_passwords_source"),
        "user_passwords",
        "source IN ('REGISTRATION', 'ENROLMENT', 'CHANGE')",
        schema="core",
    )
