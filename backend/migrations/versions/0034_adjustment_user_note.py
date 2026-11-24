"""Owner decision D-153 (2026-11-24): Super Admin decisions after the seller's window closed, and
balance adjustments without a case, with an optional message for the user.

* ``core.guard_order``: an order whose seller never sent evidence may leave
  ``AWAITING_SELLER_EVIDENCE`` for ``VERIFYING`` only when the seller's late window has closed
  (the ``SELLER_EVIDENCE_WINDOW_CLOSED`` verification event, D-119) and never through the consumer
  API. Every other rule of the trigger is unchanged.
* ``ledger.adjustments.case_ref`` may be empty: a Method 1 adjustment no longer has to name a case
  or ticket. When it does, the existing format check still applies.
* ``ledger.resale_capacity_adjustments.user_note``: the optional message SUPER_ADMIN writes for
  the user. It is shown with that row in the user's Balance Record; without it the row shows
  only the standard description and the amount.

Additive only: no existing row changes.

Revision ID: 0034_adjustment_user_note
Revises: 0033_purchase_price_capacity
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_adjustment_user_note"
down_revision: str | None = "0033_purchase_price_capacity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOTE_CHECK = "ck_resale_capacity_adjustments_user_note_length"

_OLD_RULE = "IF NEW.status = 'VERIFYING' AND NEW.seller_evidence_status <> 'ACCEPTED' THEN"
_NEW_RULE = (
    "IF NEW.status = 'VERIFYING' AND NEW.seller_evidence_status <> 'ACCEPTED'\n"
    "           AND (consumer_api OR NOT EXISTS (\n"
    "               SELECT 1 FROM core.payment_verification_events e\n"
    "               WHERE e.order_id = NEW.id\n"
    "                 AND e.event_type = 'SELLER_EVIDENCE_WINDOW_CLOSED')) THEN"
)


def _swap_guard_rule(old: str, new: str) -> None:
    """Rewrite one rule of ``core.guard_order`` in place; the rest of its body stays identical."""
    definition = (
        op.get_bind()
        .execute(sa.text("SELECT pg_get_functiondef('core.guard_order()'::regprocedure)"))
        .scalar_one()
    )
    if definition.count(old) != 1:
        raise RuntimeError("core.guard_order does not contain the expected seller-evidence rule")
    op.execute(definition.replace(old, new))


def upgrade() -> None:
    _swap_guard_rule(_OLD_RULE, _NEW_RULE)
    op.alter_column(
        "adjustments", "case_ref", existing_type=sa.String(20), nullable=True, schema="ledger"
    )
    op.add_column(
        "resale_capacity_adjustments",
        sa.Column("user_note", sa.Text(), nullable=True),
        schema="ledger",
    )
    op.create_check_constraint(
        op.f(NOTE_CHECK),
        "resale_capacity_adjustments",
        "user_note IS NULL OR length(btrim(user_note)) BETWEEN 1 AND 500",
        schema="ledger",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f(NOTE_CHECK), "resale_capacity_adjustments", schema="ledger", type_="check"
    )
    op.drop_column("resale_capacity_adjustments", "user_note", schema="ledger")
    # Append-only: rows recorded without a case are never rewritten, so the downgrade refuses.
    op.execute(
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM ledger.adjustments WHERE case_ref IS NULL) THEN "
        "RAISE EXCEPTION 'adjustments without a case exist; cannot downgrade'; END IF; END $$"
    )
    op.alter_column(
        "adjustments", "case_ref", existing_type=sa.String(20), nullable=False, schema="ledger"
    )
    _swap_guard_rule(_NEW_RULE, _OLD_RULE)
