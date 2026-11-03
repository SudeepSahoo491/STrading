"""D-119: a seller who missed the 12-hour deadline may still send evidence from 16 hours, for 48
hours. Version 2 of ``orders.seller_evidence_timeouts``; the penalty steps are unchanged.

Revision ID: 0024_seller_late_window
Revises: 0023_approve_original_product
Create Date: 2026-11-02
"""

import json
from collections.abc import Sequence

from alembic import op

revision: str = "0024_seller_late_window"
down_revision: str | None = "0023_approve_original_product"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PARAMS = {
    "freeze_after_hours": 12,
    "steps": [
        {"rule_code": "SELLER_EVIDENCE_12H", "at_hours": 12, "points_tenths": -20},
        {"rule_code": "SELLER_EVIDENCE_48H", "at_hours": 48, "points_tenths": -20},
    ],
    "repeat_rule_code": "SELLER_EVIDENCE_24H_STEP",
    "repeat_every_hours": 24,
    "repeat_points_tenths": -20,
    "late_opens_after_hours": 16,
    "late_window_hours": 48,
}


def upgrade() -> None:
    op.execute(
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "  # nosec B608 - constant values
        "approved_by, reason) VALUES ('orders.seller_evidence_timeouts', 2, "
        f"'{json.dumps(PARAMS)}'::jsonb, now(), 'owner', "
        "'Late seller evidence from 16 hours for 48 hours, always reviewed (D-119)') "
        "ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    # The policy row stays: core.policy_versions is append-only.
    pass
