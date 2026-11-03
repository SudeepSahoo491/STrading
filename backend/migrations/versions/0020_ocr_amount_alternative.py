"""D-114: keep the second reading when a leading digit may be a misread rupee sign.

Revision ID: 0020_ocr_amount_alternative
Revises: 0019_time_tolerance
Create Date: 2026-11-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_ocr_amount_alternative"
down_revision: str | None = "0019_time_tolerance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "evidence_ocr_results",
        sa.Column("amount_alternative_paise", sa.BigInteger(), nullable=True),
        schema="core",
    )


def downgrade() -> None:
    op.drop_column("evidence_ocr_results", "amount_alternative_paise", schema="core")
