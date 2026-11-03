"""D-120: forgot password and forgot username have two ways, each ending with the authenticator:
the registered phone, or one trusted Gmail. The 24-hour wait is unchanged.

The flow records which way was chosen. It is written when the flow starts and never changed (the
staff role has no UPDATE on it), and only those two operations may have one.

Revision ID: 0025_recovery_methods
Revises: 0024_seller_late_window
Create Date: 2026-11-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025_recovery_methods"
down_revision: str | None = "0024_seller_late_window"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("admin_auth_flows", sa.Column("recovery_method", sa.String(8)), schema="core")
    op.create_check_constraint(
        op.f("ck_admin_auth_flows_recovery_method"),
        "admin_auth_flows",
        "recovery_method IS NULL OR (recovery_method IN ('PHONE', 'GMAIL') "
        "AND recovery_operation IN ('RESET_PASSWORD', 'RECOVER_USERNAME'))",
        schema="core",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_admin_auth_flows_recovery_method"), "admin_auth_flows", schema="core"
    )
    op.drop_column("admin_auth_flows", "recovery_method", schema="core")
