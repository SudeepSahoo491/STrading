"""D-121 (owner, OF-10): the in-app verification before a sensitive action asks for a separate
action password and the authenticator code. The action password is never the sign-in password.

The account keeps the action password as a slow hash next to the sign-in password. The staff role
may update only these two new columns; setting one is an account event.

Revision ID: 0026_action_password
Revises: 0025_recovery_methods
Create Date: 2026-11-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.db import roles

revision: str = "0026_action_password"
down_revision: str | None = "0025_recovery_methods"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STAFF = roles.STAFF
OLD_EVENTS = (
    "CREATED",
    "APPROVED",
    "SUSPENDED",
    "RESTORED",
    "PASSWORD_CHANGED",
    "PHONE_CHANGED",
    "PRIMARY_GMAIL_CHANGED",
    "SECONDARY_GMAIL_CHANGED",
    "AUTHENTICATOR_RESET",
    "USERNAME_RECOVERED",
    "SESSIONS_REVOKED",
)
NEW_EVENTS = (*OLD_EVENTS, "ACTION_PASSWORD_SET")


def _in(values: tuple[str, ...]) -> str:
    return "event_type IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _events(values: tuple[str, ...]) -> None:
    name = op.f("ck_admin_user_events_event_type")
    op.drop_constraint(name, "admin_user_events", schema="core")
    op.create_check_constraint(name, "admin_user_events", _in(values), schema="core")


def upgrade() -> None:
    op.add_column("admin_users", sa.Column("action_password_hash", sa.Text()), schema="core")
    op.add_column(
        "admin_users",
        sa.Column("action_password_changed_at", sa.DateTime(timezone=True)),
        schema="core",
    )
    op.execute(
        "GRANT UPDATE (action_password_hash, action_password_changed_at) "
        f"ON core.admin_users TO {STAFF}"
    )
    _events(NEW_EVENTS)


def downgrade() -> None:
    op.execute("DELETE FROM core.admin_user_events WHERE event_type = 'ACTION_PASSWORD_SET'")
    _events(OLD_EVENTS)
    op.execute(
        "REVOKE UPDATE (action_password_hash, action_password_changed_at) "
        f"ON core.admin_users FROM {STAFF}"
    )
    op.drop_column("admin_users", "action_password_changed_at", schema="core")
    op.drop_column("admin_users", "action_password_hash", schema="core")
