"""Owner change request #29 (D-156): less server storage, and a review of sellers who keep
listing and cancelling.

* ``core.products.status`` gains ``RETIRED``: the product was ended by (or for) its seller. It
  is never listed by its creator again and leaves My products, but every right already granted
  stays: buyers keep their Owned Things, certificates, reviews and any resale right. (``REMOVED``
  stays the platform's take-down, which also stops access.) ``retired_at`` and
  ``retired_reason`` record when and why.
* ``core.retire_product(product, seller, reason)``: the only way the consumer API retires a
  product. It re-checks the creator, the product's state and that no ORIGINAL listing of it is
  still open; it returns false for a product already retired.
* ``core.listing_rate_overflows``: one row per seller and hour in which a listing was refused by
  the 30-per-hour limit. The order-jobs worker turns it into a review case.
* ``product.drafts`` v1: an unfinished draft is retired after 24 hours.
* ``listing.seller_cancellations`` v1: the 10th cancellation in a row by the seller himself (no
  sale in between) opens a review case.

The retention pass (D-099) then deletes the server copies nothing still needs.

Revision ID: 0036_storage_cleanup
Revises: 0035_owner_requests_nov26
Create Date: 2026-11-26
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0036_storage_cleanup"
down_revision: str | None = "0035_owner_requests_nov26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY

OLD_STATUSES = (
    "DRAFT",
    "PENDING_MODERATION",
    "APPROVED",
    "REJECTED",
    "SUSPENDED",
    "FROZEN",
    "REMOVED",
)
NEW_STATUSES = (*OLD_STATUSES, "RETIRED")
RETIRE_REASONS = (
    "SELLER_DELETED",
    "LISTING_CANCELLED",
    "LISTING_UNSOLD",
    "BUYER_CANCELLATIONS",
    "DRAFT_EXPIRED",
)
FUNCTION = "core.retire_product(uuid, uuid, text)"

POLICIES = (
    (
        "product.drafts",
        1,
        {"expire_hours": 24},
        "An unfinished product draft is deleted after 24 hours (owner, D-156)",
    ),
    (
        "listing.seller_cancellations",
        1,
        {"review_after": 10},
        "The 10th own cancellation in a row with no sale opens a review case (owner, D-156)",
    ),
)

RETIRE_PRODUCT = """
CREATE FUNCTION core.retire_product(p_product uuid, p_seller uuid, p_reason text)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    v_status text;
    v_creator uuid;
BEGIN
    IF p_reason NOT IN ('SELLER_DELETED', 'LISTING_CANCELLED', 'LISTING_UNSOLD',
                        'BUYER_CANCELLATIONS', 'DRAFT_EXPIRED') THEN
        RAISE EXCEPTION 'unknown retirement reason' USING ERRCODE = 'check_violation';
    END IF;
    SELECT status, creator_user_id INTO v_status, v_creator
    FROM core.products WHERE id = p_product FOR UPDATE;
    IF NOT FOUND OR v_creator <> p_seller THEN
        RAISE EXCEPTION 'only the creator''s own product can be retired'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF v_status = 'RETIRED' THEN
        RETURN false;
    END IF;
    IF v_status NOT IN ('DRAFT', 'PENDING_MODERATION', 'APPROVED', 'REJECTED') THEN
        RAISE EXCEPTION 'this product cannot be retired now' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT 1 FROM core.listings
        WHERE product_id = p_product AND listing_type = 'ORIGINAL'
          AND status IN ('DRAFT', 'PENDING_CONTROLS', 'PUBLISHED', 'LOCKED', 'FROZEN')
    ) THEN
        RAISE EXCEPTION 'the product still has an open listing' USING ERRCODE = 'check_violation';
    END IF;
    UPDATE core.products
    SET status = 'RETIRED', retired_at = now(), retired_reason = p_reason, updated_at = now()
    WHERE id = p_product;
    RETURN true;
END;
$$
"""


# D-156: a preview of a retired product nobody bought also gets a retention history.
# Whole function texts, so nothing is built from strings.
RETENTION_GUARD = """
CREATE OR REPLACE FUNCTION core.guard_product_file_retention() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN

    IF NOT EXISTS (
        SELECT 1 FROM core.product_files f
        JOIN core.product_versions v ON v.id = f.product_version_id
        JOIN core.products p ON p.id = v.product_id
        WHERE f.id = NEW.product_file_id
          AND (f.role = 'ORIGINAL'
               OR (f.role = 'PREVIEW' AND p.status = 'RETIRED'
                   AND NOT EXISTS (SELECT 1 FROM core.licenses l WHERE l.product_id = p.id)))
    ) THEN
        RAISE EXCEPTION 'only an original, or a preview nobody needs, has a retention history'
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (SELECT 1 FROM core.product_file_retention_events
               WHERE product_file_id = NEW.product_file_id AND event_type = 'DELETED') THEN
        RAISE EXCEPTION 'the server copy was already deleted'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""
OLD_RETENTION_GUARD = """
CREATE OR REPLACE FUNCTION core.guard_product_file_retention() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN

    IF NOT EXISTS (SELECT 1 FROM core.product_files
                   WHERE id = NEW.product_file_id AND role = 'ORIGINAL') THEN
        RAISE EXCEPTION 'only an original file has a retention history; previews are kept'
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (SELECT 1 FROM core.product_file_retention_events
               WHERE product_file_id = NEW.product_file_id AND event_type = 'DELETED') THEN
        RAISE EXCEPTION 'the server copy was already deleted'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_products_status"), "products", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_products_status"), "products", _in("status", NEW_STATUSES), schema="core"
    )
    op.add_column("products", sa.Column("retired_at", sa.DateTime(timezone=True)), schema="core")
    op.add_column("products", sa.Column("retired_reason", sa.String(32)), schema="core")
    op.create_check_constraint(
        op.f("ck_products_retired"),
        "products",
        "(status = 'RETIRED') = (retired_at IS NOT NULL) "
        f"AND (retired_at IS NULL) = (retired_reason IS NULL) "
        f"AND (retired_reason IS NULL OR {_in('retired_reason', RETIRE_REASONS)})",
        schema="core",
    )
    op.execute(f"GRANT UPDATE (retired_at, retired_reason) ON core.products TO {ADMIN}")

    op.execute(RETIRE_PRODUCT)
    op.execute(owned_by_migrator("FUNCTION", FUNCTION))
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {APP}, {ADMIN}")

    op.execute(RETENTION_GUARD)

    op.create_table(
        "listing_rate_overflows",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("core.users.id"), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("user_id", "window_start"),
        schema="core",
    )
    op.execute(owned_by_migrator("TABLE", "core.listing_rate_overflows"))
    op.execute("REVOKE ALL ON core.listing_rate_overflows FROM PUBLIC")
    # ON CONFLICT needs to read the arbiter columns; nothing else is readable.
    op.execute(
        f"GRANT INSERT, SELECT (user_id, window_start) ON core.listing_rate_overflows TO {APP}"
    )
    op.execute(f"GRANT SELECT ON core.listing_rate_overflows TO {ADMIN}, {READONLY}")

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
    op.drop_table("listing_rate_overflows", schema="core")
    op.execute(OLD_RETENTION_GUARD)
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.drop_constraint(op.f("ck_products_retired"), "products", schema="core", type_="check")
    op.drop_column("products", "retired_reason", schema="core")
    op.drop_column("products", "retired_at", schema="core")
    op.drop_constraint(op.f("ck_products_status"), "products", schema="core", type_="check")
    op.create_check_constraint(
        op.f("ck_products_status"), "products", _in("status", OLD_STATUSES), schema="core"
    )
