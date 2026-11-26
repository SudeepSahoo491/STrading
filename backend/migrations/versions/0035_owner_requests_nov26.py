"""Owner change requests of 2026-11-26 (D-155): tutorial videos, destination names, a one-hour
listing time that restarts after a cancelled or expired order, and the third buyer cancellation.

* ``core.tutorial_items``: up to three tutorial slots (1-3), each a heading with an optional
  text and an optional video (at least one of the two). A video lives in the private tutorials
  bucket; the row names its object key only. The admin API writes, the consumer API reads;
  every change is audited.
* ``core.payout_destinations.label``: the seller's own name for a destination ("PhonePe QR").
  It is display text only; payment never depends on it.
* ``core.listings.for_sale_since``: when the listing's current time for sale began. Set at
  publication and again whenever a buyer's hold is released; listings for sale now start at this
  migration (owner: "give them 1 hour from release").
* ``listing.lifetime`` v2: one hour (owner, supersedes D-122's 48 hours).
* ``listing.buyer_cancellations`` v1: the listing ends at the third buyer cancellation.

Additive only: no existing row except the new column's start time changes.

Revision ID: 0035_owner_requests_nov26
Revises: 0034_adjustment_user_note
Create Date: 2026-11-26
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0035_owner_requests_nov26"
down_revision: str | None = "0034_adjustment_user_note"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY

POLICIES = (
    (
        "listing.lifetime",
        2,
        {"for_sale_hours": 1},
        "An unsold listing ends after 1 hour; the hour restarts when it comes back (D-155)",
    ),
    (
        "listing.buyer_cancellations",
        1,
        {"ends_after": 3},
        "A listing ends at its third buyer cancellation; its capacity returns (D-155)",
    ),
)


def upgrade() -> None:
    op.create_table(
        "tutorial_items",
        sa.Column("slot", sa.SmallInteger(), primary_key=True),
        sa.Column("heading", sa.String(80), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("object_key", sa.String(200), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.String(64), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("slot BETWEEN 1 AND 3", name="slot"),
        sa.CheckConstraint("length(btrim(heading)) BETWEEN 1 AND 80", name="heading"),
        sa.CheckConstraint("size_bytes IS NULL OR size_bytes > 0", name="size"),
        sa.CheckConstraint("body IS NULL OR length(btrim(body)) BETWEEN 1 AND 4000", name="body"),
        sa.CheckConstraint("(object_key IS NULL) = (size_bytes IS NULL)", name="video_pair"),
        sa.CheckConstraint("body IS NOT NULL OR object_key IS NOT NULL", name="has_content"),
        sa.CheckConstraint(
            "object_key IS NULL OR object_key ~ '^tutorials/slot[1-3]/[0-9a-f-]{36}\\.mp4$'",
            name="object_key",
        ),
        schema="core",
    )
    op.execute(owned_by_migrator("TABLE", "core.tutorial_items"))
    op.execute("REVOKE ALL ON core.tutorial_items FROM PUBLIC")
    op.execute(f"GRANT SELECT ON core.tutorial_items TO {APP}, {READONLY}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON core.tutorial_items TO {ADMIN}")

    op.add_column(
        "payout_destinations", sa.Column("label", sa.String(40), nullable=True), schema="core"
    )
    op.create_check_constraint(
        op.f("ck_payout_destinations_label"),
        "payout_destinations",
        "label IS NULL OR length(btrim(label)) BETWEEN 1 AND 40",
        schema="core",
    )
    op.execute(f"GRANT INSERT (label), UPDATE (label) ON core.payout_destinations TO {APP}")
    op.execute(f"GRANT SELECT (label) ON core.payout_destinations TO {READONLY}")

    op.add_column(
        "listings",
        sa.Column("for_sale_since", sa.DateTime(timezone=True), nullable=True),
        schema="core",
    )
    op.execute(f"GRANT UPDATE (for_sale_since) ON core.listings TO {APP}, {ADMIN}")
    op.execute(
        "UPDATE core.listings SET for_sale_since = now() WHERE status IN ('PUBLISHED', 'LOCKED')"
    )

    for key, version, params, reason in POLICIES:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
                "approved_by, reason) VALUES (:k, :v, CAST(:p AS jsonb), now(), 'owner', :r) "
                "ON CONFLICT DO NOTHING"
            ),
            {"k": key, "v": version, "p": json.dumps(params), "r": reason},
        )


def downgrade() -> None:
    # Policy rows stay: core.policy_versions is append-only.
    op.drop_column("listings", "for_sale_since", schema="core")
    op.drop_constraint(
        op.f("ck_payout_destinations_label"), "payout_destinations", schema="core", type_="check"
    )
    op.drop_column("payout_destinations", "label", schema="core")
    op.drop_table("tutorial_items", schema="core")
