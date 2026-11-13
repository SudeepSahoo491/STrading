"""D-111 and D-112: amounts read from the seller's screenshot, and a small shortfall allowed.

* D-111: ``amount_claimed_paise`` may be empty for a seller's submission only. A buyer's typed
  amount stays required. Submitted rows stay immutable: nothing is written back from OCR.
* D-112: a new version of ``verification.matching`` with ``amount_tolerance_paise`` 99, so a
  payment app's small charge does not stop a match. The older versions stay.

Revision ID: 0018_seller_amount_from_ocr
Revises: 0017_legal_documents
Create Date: 2026-11-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018_seller_amount_from_ocr"
down_revision: str | None = "0017_legal_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "core.payment_evidence_submissions"
GUARD = "ck_payment_evidence_submissions_buyer_amount_required"
TOLERANCE_PAISE = 99


def upgrade() -> None:
    op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN amount_claimed_paise DROP NOT NULL")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {GUARD} "
        "CHECK (role = 'SELLER' OR amount_claimed_paise IS NOT NULL)"
    )
    op.execute(
        "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "  # nosec B608 - constant values
        "approved_by, reason) "
        "SELECT policy_key, version + 1, "
        f"params || '{{\"amount_tolerance_paise\": {TOLERANCE_PAISE}}}'::jsonb, now(), 'owner', "
        "'A shortfall under one rupee is allowed (D-112)' "
        "FROM core.policy_versions WHERE policy_key = 'verification.matching' "
        "ORDER BY version DESC LIMIT 1"
    )


def downgrade() -> None:
    # The new policy version stays: core.policy_versions is append-only, and older code ignores
    # nothing it needs from it.
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {GUARD}")
    # The older schema has no empty amounts: use the order's amount, past the immutability guard.
    op.execute(f"ALTER TABLE {TABLE} DISABLE TRIGGER USER")
    op.execute(
        f"UPDATE {TABLE} s SET amount_claimed_paise = o.amount_paise FROM core.orders o "  # nosec B608 - constant identifiers
        "WHERE o.id = s.order_id AND s.amount_claimed_paise IS NULL"
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE TRIGGER USER")
    op.execute(f"ALTER TABLE {TABLE} ALTER COLUMN amount_claimed_paise SET NOT NULL")
