"""D-114: an order amount never chooses between two OCR readings, so the second reading goes.

Revision ID: 0021_drop_ocr_alternative
Revises: 0020_ocr_amount_alternative
Create Date: 2026-11-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_drop_ocr_alternative"
down_revision: str | None = "0020_ocr_amount_alternative"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("evidence_ocr_results", "amount_alternative_paise", schema="core")


def downgrade() -> None:
    op.add_column(
        "evidence_ocr_results",
        sa.Column("amount_alternative_paise", sa.BigInteger(), nullable=True),
        schema="core",
    )
