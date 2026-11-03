"""D-122 item 2 (owner): a listing stays for sale for 48 hours. A listing still unsold then ends by
itself and the selling capacity it reserved returns to the seller. Version 1 of
``listing.lifetime``; the jobs worker applies it.

Revision ID: 0027_listing_lifetime
Revises: 0026_action_password
Create Date: 2026-11-03
"""

import json
from collections.abc import Sequence

from alembic import op

revision: str = "0027_listing_lifetime"
down_revision: str | None = "0026_action_password"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PARAMS = {"for_sale_hours": 48}


def upgrade() -> None:
    op.execute(
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "  # nosec B608 - constant values
        "approved_by, reason) VALUES ('listing.lifetime', 1, "
        f"'{json.dumps(PARAMS)}'::jsonb, now(), 'owner', "
        "'An unsold listing ends after 48 hours and its capacity returns (D-122)') "
        "ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    # The policy row stays: core.policy_versions is append-only.
    pass
