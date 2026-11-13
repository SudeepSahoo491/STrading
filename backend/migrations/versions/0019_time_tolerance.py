"""D-113: the buyer's and seller's screenshot times must agree within five minutes.

A new version of ``verification.matching``. The older versions stay, because the table is
append-only.

Revision ID: 0019_time_tolerance
Revises: 0018_seller_amount_from_ocr
Create Date: 2026-11-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0019_time_tolerance"
down_revision: str | None = "0018_seller_amount_from_ocr"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
        "approved_by, reason) "
        "SELECT policy_key, version + 1, "
        "params || '{\"time_tolerance_minutes\": 5}'::jsonb, now(), 'owner', "
        "'Screenshot times must agree (D-113)' "
        "FROM core.policy_versions WHERE policy_key = 'verification.matching' "
        "ORDER BY version DESC LIMIT 1"
    )


def downgrade() -> None:
    """Nothing to undo: ``core.policy_versions`` is append-only."""
