"""Listings, licences (read model) and the resale-capacity ledger (PDF §6, §7, §8, §12, §13,
§28, §52, §54, §76–§79; owner decisions D-049 and D-051).

Tables:

* ``core.licenses``, ``core.license_status_events``, ``core.licence_transfer_events``: the
  licence data model moved into P5 (D-049 item 7) as the authoritative read model of the
  RESALE rights gate. **Nothing in P5 writes licence rows**: purchase-derived licences and
  transfers are created by the P6 finalization transaction, which also adds the writer grants.
* ``core.listings`` (one copy each, D-049 item 2), ``core.listing_status_events`` and
  ``core.listing_control_results`` (``PENDING_CONTROL`` is never a pass, D-049 item 9).
* ``ledger.resale_capacity_lots`` (immutable; created only by P6 finalization under the
  eligibility contract, D-049 item 13), ``ledger.resale_capacity_reservations`` and their
  ``..._closures``, ``ledger.resale_capacity_consumptions`` and
  ``ledger.resale_capacity_adjustments``. Every capacity table is append-only: remaining
  capacity is derived (``ledger.resale_capacity_lot_balances``), never stored or rewritten
  (§52, §54).

Database guards (defence in depth behind the listing use cases):

* a listing is inserted as ``DRAFT`` only; the consumer API role may only make the P5
  transitions (publish, buyer hold and release, cancel) and can never set ``SOLD``,
  ``FROZEN`` or ``REMOVED``; terminal states never change;
* ``PUBLISHED`` needs every required control's latest result to be ``PASSED`` and no latest
  ``FAILED`` (``core.listing_controls_passed``); the P8 controls start as ``PENDING_CONTROL``;
* the consumer API role can record a P8-owned control only as ``PENDING_CONTROL``, so it can
  never fake a P8 result.

Seeds (owner-approved values, each with an audit row; skipped if a version exists):
``listing.price_rules`` V1 (₹101 minimum, ₹10,000 maximum; D-049 item 12),
``discovery.price_bands`` V1 (the three PDF §8 bands; D-049 items 3 and 11) and
``licence.types`` V1 (``PERSONAL_NO_RESALE`` and ``PERSONAL_RESALE`` only; D-051).

Revision ID: 0007_listings_and_capacity
Revises: 0006_products_and_rights
Create Date: 2026-09-27
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0007_listings_and_capacity"
down_revision: str | None = "0006_products_and_rights"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY = roles.APP, roles.ADMIN, roles.READONLY

LICENCE_STATUSES = ("ACTIVE", "TRANSFERRED", "REVOKED", "SUSPENDED", "EXPIRED")
LISTING_TYPES = ("ORIGINAL", "RESALE")
LISTING_STATUSES = (
    "DRAFT",
    "PENDING_CONTROLS",
    "PUBLISHED",
    "LOCKED",
    "SOLD",
    "CANCELLED",
    "FROZEN",
    "REMOVED",
)
CONTROL_RESULTS = ("PASSED", "FAILED", "PENDING_CONTROL")
# Controls whose engines belong to P8 (D-049 item 9). Kept in sync with
# strading.listings.controls.P8_CONTROLS; a later phase replaces the SQL function below.
P8_CONTROLS = ("BEHAVIOUR_RESTRICTIONS", "FRAUD_RISK", "BLOCKING_CASES")
CAPACITY_MODELS = ("ITEM_BOUND", "POOLED")
# Automatic capacity deductions (D-054). Kept in sync with strading.listings.capacity.
ADJUSTMENT_SOURCES = ("SELLER_OVERPAYMENT",)

TABLES = (
    "core.licenses",
    "core.license_status_events",
    "core.licence_transfer_events",
    "core.listings",
    "core.listing_status_events",
    "core.listing_control_results",
    "ledger.resale_capacity_lots",
    "ledger.resale_capacity_reservations",
    "ledger.resale_capacity_reservation_closures",
    "ledger.resale_capacity_consumptions",
    "ledger.resale_capacity_adjustments",
)
APPEND_ONLY = (
    "core.license_status_events",
    "core.licence_transfer_events",
    "core.listing_status_events",
    "core.listing_control_results",
    "ledger.resale_capacity_lots",
    "ledger.resale_capacity_reservations",
    "ledger.resale_capacity_reservation_closures",
    "ledger.resale_capacity_consumptions",
    "ledger.resale_capacity_adjustments",
)
FUNCTIONS = (
    "core.listing_required_controls()",
    "core.listing_controls_passed(uuid)",
    "core.guard_listing_status()",
    "core.guard_listing_control_result()",
)

SEED_ACTOR = "system:migration"
PRICE_RULES_KEY = "listing.price_rules"
PRICE_RULES = {
    "min_price_paise": 10_100,  # ₹101 (owner, D-049 item 12)
    "max_price_paise": 1_000_000,  # ₹10,000 (owner, D-049 item 12)
    "category_max_price_paise": {},
}
PRICE_BANDS_KEY = "discovery.price_bands"
PRICE_BANDS = {
    # PDF §8, exactly (owner, D-049 items 3 and 11). Discovery filters, not listing limits.
    "bands": [
        {"min_paise": 10_000, "max_paise": 50_000},
        {"min_paise": 50_000, "max_paise": 199_900},
        {"min_paise": 200_000, "max_paise": 1_000_000},
    ]
}
LICENCE_TYPES_KEY = "licence.types"
_PERSONAL = ["VIEW_IN_APP", "PERSONAL_USE"]
LICENCE_TYPES = {
    # Owner (D-051): only these two platform licence types in V1. They are STrading platform
    # licences and grant no copyright ownership and no external commercial rights.
    "codes": {
        "PERSONAL_NO_RESALE": {
            "display_name": "Personal use",
            "permitted_actions": _PERSONAL,
            "resale_allowed": False,
            "transfer_allowed": False,
            "derivative_creation_allowed": False,
            "derivative_resale_allowed": False,
            "term": "PERPETUAL_UNTIL_REVOKED",
            "offerable": True,
        },
        "PERSONAL_RESALE": {
            "display_name": "Personal use, resellable",
            "permitted_actions": _PERSONAL,
            "resale_allowed": True,
            "transfer_allowed": True,
            "derivative_creation_allowed": False,
            "derivative_resale_allowed": False,
            "term": "PERPETUAL_UNTIL_REVOKED",
            "offerable": True,
        },
    }
}
SEEDS = (
    (PRICE_RULES_KEY, PRICE_RULES, "Listing price limits ₹101–₹10,000 (owner decision D-049)"),
    (PRICE_BANDS_KEY, PRICE_BANDS, "Discovery price bands from PDF §8 (owner decision D-049)"),
    (LICENCE_TYPES_KEY, LICENCE_TYPES, "V1 platform licence types (owner decision D-051)"),
)


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _fk(
    table: str, column: str, target: str, *, name: str | None = None
) -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    # Explicit short names where the convention would exceed PostgreSQL's 63 characters.
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(name or f"fk_{table}_{column}_{target_table}")
    )


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _create_licences() -> None:
    op.create_table(
        "licenses",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("product_id"),
        _uuid("product_version_id"),
        _uuid("grantor_user_id"),
        _uuid("grantee_user_id"),
        _uuid("original_order_id", nullable=True),  # FK to core.orders added in P6
        sa.Column("licence_type_code", sa.String(length=32), nullable=False),
        sa.Column("licence_type_policy_version", sa.Integer(), nullable=False),
        sa.Column(
            "permitted_actions",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("resale_allowed", sa.Boolean(), nullable=False),
        sa.Column("transfer_allowed", sa.Boolean(), nullable=False),
        sa.Column("derivative_creation_allowed", sa.Boolean(), nullable=False),
        sa.Column("derivative_resale_allowed", sa.Boolean(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default=sa.text("'ACTIVE'"), nullable=False
        ),
        sa.Column("product_file_hash", sa.String(length=64), nullable=True),
        sa.Column("licence_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("platform_terms_version", sa.String(length=32), nullable=True),
        sa.Column("licence_hash", sa.String(length=64), nullable=True),
        _uuid("parent_license_id", nullable=True),
        _now("issued_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licenses")),
        sa.UniqueConstraint("public_id", name=op.f("uq_licenses_public_id")),
        sa.UniqueConstraint("original_order_id", name=op.f("uq_licenses_original_order_id")),
        _fk("licenses", "product_id", "core.products"),
        _fk("licenses", "product_version_id", "core.product_versions"),
        _fk("licenses", "grantor_user_id", "core.users"),
        _fk("licenses", "grantee_user_id", "core.users"),
        _fk("licenses", "parent_license_id", "core.licenses"),
        _ck("licenses", "status", _in("status", LICENCE_STATUSES)),
        _ck("licenses", "policy_version_positive", "licence_type_policy_version >= 1"),
        _ck("licenses", "licence_version_positive", "licence_version >= 1"),
        _ck("licenses", "resale_needs_transfer", "NOT resale_allowed OR transfer_allowed"),
        _ck(
            "licenses",
            "product_file_hash_format",
            "product_file_hash IS NULL OR product_file_hash ~ '^[0-9a-f]{64}$'",
        ),
        _ck(
            "licenses",
            "licence_hash_format",
            "licence_hash IS NULL OR licence_hash ~ '^[0-9a-f]{64}$'",
        ),
        _ck("licenses", "not_own_parent", "parent_license_id IS NULL OR parent_license_id <> id"),
        schema="core",
    )
    op.create_index(
        "ix_licenses_grantee_user_id_status",
        "licenses",
        ["grantee_user_id", "status"],
        schema="core",
    )
    op.create_index("ix_licenses_product_id", "licenses", ["product_id"], schema="core")

    op.create_table(
        "license_status_events",
        _uuid("id"),
        _uuid("license_id"),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        _uuid("order_id", nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_license_status_events")),
        _fk("license_status_events", "license_id", "core.licenses"),
        _ck("license_status_events", "to_status", _in("to_status", LICENCE_STATUSES)),
        schema="core",
    )
    op.create_index(
        "ix_license_status_events_license_id",
        "license_status_events",
        ["license_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "licence_transfer_events",
        _uuid("id"),
        _uuid("from_license_id"),
        _uuid("to_license_id"),
        _uuid("previous_holder_user_id"),
        _uuid("new_holder_user_id"),
        _uuid("order_id", nullable=True),  # FK added in P6
        sa.Column("transaction_ref", sa.String(length=64), nullable=True),
        _uuid("product_version_id"),
        sa.Column("licence_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_licence_transfer_events")),
        sa.UniqueConstraint("to_license_id", name=op.f("uq_licence_transfer_events_to_license_id")),
        _fk("licence_transfer_events", "from_license_id", "core.licenses"),
        _fk("licence_transfer_events", "to_license_id", "core.licenses"),
        _fk("licence_transfer_events", "previous_holder_user_id", "core.users"),
        _fk("licence_transfer_events", "new_holder_user_id", "core.users"),
        _fk("licence_transfer_events", "product_version_id", "core.product_versions"),
        _ck("licence_transfer_events", "status", _in("status", ("COMPLETED", "REVERSED"))),
        _ck(
            "licence_transfer_events",
            "distinct_licences",
            "from_license_id <> to_license_id",
        ),
        schema="core",
    )
    op.create_index(
        "ix_licence_transfer_events_from_license_id",
        "licence_transfer_events",
        ["from_license_id"],
        schema="core",
    )


def _create_listings() -> None:
    op.create_table(
        "listings",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("seller_user_id"),
        _uuid("product_id"),
        _uuid("product_version_id"),
        sa.Column("listing_type", sa.String(length=16), nullable=False),
        _uuid("source_license_id", nullable=True),
        sa.Column("licence_type_code", sa.String(length=32), nullable=False),
        sa.Column("licence_type_policy_version", sa.Integer(), nullable=False),
        sa.Column("display_title", sa.String(length=120), nullable=True),
        sa.Column("display_description", sa.Text(), nullable=True),
        sa.Column("price_paise", sa.BigInteger(), nullable=False),
        sa.Column("price_policy_version", sa.Integer(), nullable=False),
        sa.Column("max_allowed_price_paise_at_publish", sa.BigInteger(), nullable=True),
        sa.Column("capacity_model_snapshot", sa.String(length=16), nullable=True),
        sa.Column(
            "status", sa.String(length=32), server_default=sa.text("'DRAFT'"), nullable=False
        ),
        _uuid("hold_buyer_user_id", nullable=True),
        _uuid("hold_token", nullable=True),
        _uuid("hold_reference", nullable=True),
        _ts("hold_expires_at"),
        _ts("held_at"),
        _uuid("sale_order_id", nullable=True),  # FK to core.orders added in P6
        _now("created_at"),
        _ts("published_at"),
        _ts("sold_at"),
        _ts("cancelled_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_listings")),
        sa.UniqueConstraint("public_id", name=op.f("uq_listings_public_id")),
        _fk("listings", "seller_user_id", "core.users"),
        _fk("listings", "product_id", "core.products"),
        _fk("listings", "product_version_id", "core.product_versions"),
        _fk("listings", "source_license_id", "core.licenses"),
        _fk("listings", "hold_buyer_user_id", "core.users"),
        _ck("listings", "listing_type", _in("listing_type", LISTING_TYPES)),
        _ck("listings", "status", _in("status", LISTING_STATUSES)),
        _ck(
            "listings",
            "capacity_model_snapshot",
            f"capacity_model_snapshot IS NULL OR {_in('capacity_model_snapshot', CAPACITY_MODELS)}",
        ),
        _ck("listings", "price_positive", "price_paise > 0"),
        _ck(
            "listings",
            "max_allowed_positive",
            "max_allowed_price_paise_at_publish IS NULL OR max_allowed_price_paise_at_publish > 0",
        ),
        _ck(
            "listings",
            "resale_has_licence",
            "(listing_type = 'RESALE') = (source_license_id IS NOT NULL)",
        ),
        _ck(
            "listings",
            "hold_iff_locked",
            "(status = 'LOCKED') = (hold_token IS NOT NULL) "
            "AND (hold_token IS NULL) = (hold_buyer_user_id IS NULL) "
            "AND (hold_token IS NULL) = (hold_expires_at IS NULL) "
            "AND (hold_token IS NULL) = (held_at IS NULL)",
        ),
        _ck("listings", "not_held_by_seller", "hold_buyer_user_id <> seller_user_id"),
        _ck(
            "listings",
            "display_title_length",
            "display_title IS NULL OR char_length(btrim(display_title)) BETWEEN 1 AND 120",
        ),
        _ck(
            "listings",
            "display_description_length",
            "display_description IS NULL OR char_length(display_description) <= 5000",
        ),
        _ck("listings", "sold_has_order", "status <> 'SOLD' OR sale_order_id IS NOT NULL"),
        _ck(
            "listings",
            "policy_versions_positive",
            "price_policy_version >= 1 AND licence_type_policy_version >= 1",
        ),
        schema="core",
    )
    # Discovery: available listings ordered by price or by freshness (§27; D-049 item 3).
    op.create_index(
        "ix_listings_discovery_price",
        "listings",
        ["price_paise", "id"],
        schema="core",
        postgresql_where=sa.text("status IN ('PUBLISHED', 'LOCKED')"),
    )
    op.create_index(
        "ix_listings_discovery_published",
        "listings",
        ["published_at", "id"],
        schema="core",
        postgresql_where=sa.text("status IN ('PUBLISHED', 'LOCKED')"),
    )
    op.create_index(
        "ix_listings_seller_user_id_created_at",
        "listings",
        ["seller_user_id", "created_at"],
        schema="core",
    )
    op.create_index("ix_listings_product_id", "listings", ["product_id"], schema="core")
    # A licence can be resold once at a time: one non-terminal listing per licence.
    op.create_index(
        "uq_listings_source_license_id_active",
        "listings",
        ["source_license_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text(
            "status IN ('DRAFT', 'PENDING_CONTROLS', 'PUBLISHED', 'LOCKED', 'FROZEN')"
        ),
    )

    op.create_table(
        "listing_status_events",
        _uuid("id"),
        _uuid("listing_id"),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        _uuid("hold_reference", nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_listing_status_events")),
        _fk("listing_status_events", "listing_id", "core.listings"),
        _ck("listing_status_events", "to_status", _in("to_status", LISTING_STATUSES)),
        schema="core",
    )
    op.create_index(
        "ix_listing_status_events_listing_id",
        "listing_status_events",
        ["listing_id", "created_at"],
        schema="core",
    )

    op.create_table(
        "listing_control_results",
        _uuid("id"),
        _uuid("listing_id"),
        sa.Column("control_code", sa.String(length=40), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("detail_code", sa.String(length=64), nullable=True),
        sa.Column("recorded_by", sa.String(length=64), nullable=False),
        _now("evaluated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_listing_control_results")),
        _fk("listing_control_results", "listing_id", "core.listings"),
        _ck("listing_control_results", "result", _in("result", CONTROL_RESULTS)),
        _ck(
            "listing_control_results",
            "control_code_format",
            "control_code ~ '^[A-Z][A-Z0-9_]{2,39}$'",
        ),
        schema="core",
    )
    op.create_index(
        "ix_listing_control_results_listing_id_code",
        "listing_control_results",
        ["listing_id", "control_code", "id"],
        schema="core",
    )


def _create_capacity() -> None:
    op.create_table(
        "resale_capacity_lots",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("user_id"),
        _uuid("source_order_id"),  # FK to core.orders added in P6
        _uuid("source_license_id"),
        sa.Column("principal_value_paise", sa.BigInteger(), nullable=False),
        sa.Column("reward_value_paise", sa.BigInteger(), nullable=False),
        sa.Column("total_capacity_paise", sa.BigInteger(), nullable=False),
        sa.Column("reward_policy_version", sa.Integer(), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resale_capacity_lots")),
        sa.UniqueConstraint("public_id", name=op.f("uq_resale_capacity_lots_public_id")),
        sa.UniqueConstraint(
            "source_order_id", name=op.f("uq_resale_capacity_lots_source_order_id")
        ),
        sa.UniqueConstraint(
            "source_license_id", name=op.f("uq_resale_capacity_lots_source_license_id")
        ),
        _fk("resale_capacity_lots", "user_id", "core.users"),
        _fk("resale_capacity_lots", "source_license_id", "core.licenses"),
        _ck("resale_capacity_lots", "principal_positive", "principal_value_paise > 0"),
        _ck("resale_capacity_lots", "reward_not_negative", "reward_value_paise >= 0"),
        _ck(
            "resale_capacity_lots",
            "total_is_sum",
            "total_capacity_paise = principal_value_paise + reward_value_paise",
        ),
        schema="ledger",
    )
    # Deterministic FIFO (§12): oldest lot first, ties broken by id.
    op.create_index(
        "ix_resale_capacity_lots_user_fifo",
        "resale_capacity_lots",
        ["user_id", "created_at", "id"],
        schema="ledger",
    )

    op.create_table(
        "resale_capacity_reservations",
        _uuid("id"),
        _uuid("user_id"),
        _uuid("listing_id"),
        _uuid("lot_id", nullable=True),  # ITEM_BOUND: the lot of the licence being resold
        sa.Column("capacity_model", sa.String(length=16), nullable=False),
        sa.Column("reserved_paise", sa.BigInteger(), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resale_capacity_reservations")),
        sa.UniqueConstraint("listing_id", name=op.f("uq_resale_capacity_reservations_listing_id")),
        _fk("resale_capacity_reservations", "user_id", "core.users"),
        _fk("resale_capacity_reservations", "listing_id", "core.listings"),
        _fk("resale_capacity_reservations", "lot_id", "ledger.resale_capacity_lots"),
        _ck(
            "resale_capacity_reservations",
            "capacity_model",
            _in("capacity_model", CAPACITY_MODELS),
        ),
        _ck("resale_capacity_reservations", "reserved_positive", "reserved_paise > 0"),
        _ck(
            "resale_capacity_reservations",
            "item_bound_has_lot",
            "(capacity_model = 'ITEM_BOUND') = (lot_id IS NOT NULL)",
        ),
        schema="ledger",
    )
    op.create_index(
        "ix_resale_capacity_reservations_user_id",
        "resale_capacity_reservations",
        ["user_id"],
        schema="ledger",
    )

    op.create_table(
        "resale_capacity_reservation_closures",
        _uuid("id"),
        _uuid("reservation_id"),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        _uuid("sale_order_id", nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resale_capacity_reservation_closures")),
        sa.UniqueConstraint(
            "reservation_id", name=op.f("uq_resale_capacity_reservation_closures_reservation_id")
        ),
        _fk(
            "resale_capacity_reservation_closures",
            "reservation_id",
            "ledger.resale_capacity_reservations",
            name="fk_resale_capacity_reservation_closures_reservation",
        ),
        _ck(
            "resale_capacity_reservation_closures",
            "kind",
            _in("kind", ("CONSUMED", "RELEASED")),
        ),
        _ck(
            "resale_capacity_reservation_closures",
            "consumed_has_order",
            "kind <> 'CONSUMED' OR sale_order_id IS NOT NULL",
        ),
        schema="ledger",
    )

    op.create_table(
        "resale_capacity_consumptions",
        _uuid("id"),
        _uuid("user_id"),
        _uuid("sale_order_id"),  # FK to core.orders added in P6
        _uuid("listing_id"),
        # NULL: drawn from the user's admin credit not tied to a lot (D-054).
        _uuid("lot_id", nullable=True),
        _uuid("reservation_id"),
        sa.Column("consumed_amount_paise", sa.BigInteger(), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resale_capacity_consumptions")),
        sa.UniqueConstraint(
            "sale_order_id", "lot_id", name=op.f("uq_resale_capacity_consumptions_sale_order_lot")
        ),
        _fk("resale_capacity_consumptions", "user_id", "core.users"),
        _fk("resale_capacity_consumptions", "listing_id", "core.listings"),
        _fk("resale_capacity_consumptions", "lot_id", "ledger.resale_capacity_lots"),
        _fk(
            "resale_capacity_consumptions",
            "reservation_id",
            "ledger.resale_capacity_reservations",
            name="fk_resale_capacity_consumptions_reservation",
        ),
        _ck("resale_capacity_consumptions", "amount_positive", "consumed_amount_paise > 0"),
        schema="ledger",
    )
    op.create_index(
        "ix_resale_capacity_consumptions_lot_id",
        "resale_capacity_consumptions",
        ["lot_id"],
        schema="ledger",
    )

    op.create_table(
        "resale_capacity_adjustments",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("user_id"),
        _uuid("lot_id", nullable=True),
        _uuid("case_id", nullable=True),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("adjustment_kind", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        # ADMIN: a staff correction (P10). SYSTEM: an automatic deduction (D-054), e.g. a
        # seller overpayment found by P6, recorded once per source.
        sa.Column(
            "actor_type", sa.String(length=16), server_default=sa.text("'ADMIN'"), nullable=False
        ),
        sa.Column("admin_id", sa.String(length=32), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=True),
        _uuid("source_ref", nullable=True),
        _uuid("approval_id", nullable=True),
        sa.Column("old_derived_paise", sa.BigInteger(), nullable=True),
        sa.Column("new_derived_paise", sa.BigInteger(), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resale_capacity_adjustments")),
        sa.UniqueConstraint("public_id", name=op.f("uq_resale_capacity_adjustments_public_id")),
        _fk("resale_capacity_adjustments", "user_id", "core.users"),
        _fk("resale_capacity_adjustments", "lot_id", "ledger.resale_capacity_lots"),
        _ck("resale_capacity_adjustments", "amount_not_zero", "amount_paise <> 0"),
        _ck(
            "resale_capacity_adjustments",
            "kind",
            _in("adjustment_kind", ("DELTA", "SET_TO_TARGET")),
        ),
        _ck(
            "resale_capacity_adjustments",
            "reason_present",
            "char_length(btrim(reason)) BETWEEN 1 AND 2000",
        ),
        _ck(
            "resale_capacity_adjustments",
            "actor_type",
            _in("actor_type", ("ADMIN", "SYSTEM")),
        ),
        _ck(
            "resale_capacity_adjustments",
            "admin_iff_admin_actor",
            "(actor_type = 'ADMIN') = (admin_id IS NOT NULL)",
        ),
        _ck(
            "resale_capacity_adjustments",
            "system_has_source",
            "actor_type <> 'SYSTEM' OR (source_type IS NOT NULL AND source_ref IS NOT NULL)",
        ),
        _ck(
            "resale_capacity_adjustments",
            "source_type",
            f"source_type IS NULL OR {_in('source_type', ADJUSTMENT_SOURCES)}",
        ),
        schema="ledger",
    )
    # An automatic deduction happens once per source (for example once per overpaid order).
    op.create_index(
        "uq_resale_capacity_adjustments_source",
        "resale_capacity_adjustments",
        ["source_type", "source_ref"],
        unique=True,
        schema="ledger",
        postgresql_where=sa.text("source_type IS NOT NULL"),
    )
    op.create_index(
        "ix_resale_capacity_adjustments_user_id",
        "resale_capacity_adjustments",
        ["user_id"],
        schema="ledger",
    )


def _create_views_and_guards() -> None:
    # Remaining capacity per lot is derived, never stored (§52, §54).
    op.execute(
        """
        CREATE VIEW ledger.resale_capacity_lot_balances AS
        SELECT l.id AS lot_id, l.public_id, l.user_id, l.source_license_id, l.created_at,
               l.total_capacity_paise,
               COALESCE(c.consumed, 0)::bigint AS consumed_paise,
               COALESCE(a.adjusted, 0)::bigint AS adjusted_paise,
               (l.total_capacity_paise - COALESCE(c.consumed, 0)
                + COALESCE(a.adjusted, 0))::bigint AS remaining_paise
        FROM ledger.resale_capacity_lots l
        LEFT JOIN (
            SELECT lot_id, SUM(consumed_amount_paise) AS consumed
            FROM ledger.resale_capacity_consumptions GROUP BY lot_id
        ) c ON c.lot_id = l.id
        LEFT JOIN (
            SELECT lot_id, SUM(amount_paise) AS adjusted
            FROM ledger.resale_capacity_adjustments WHERE lot_id IS NOT NULL GROUP BY lot_id
        ) a ON a.lot_id = l.id
        """
    )
    op.execute(owned_by_migrator("VIEW", "ledger.resale_capacity_lot_balances"))
    op.execute("REVOKE ALL ON ledger.resale_capacity_lot_balances FROM PUBLIC")

    required = ", ".join(repr(code) for code in P8_CONTROLS)
    op.execute(
        "CREATE FUNCTION core.listing_required_controls() RETURNS text[] "
        f"LANGUAGE sql IMMUTABLE AS $$ SELECT ARRAY[{required}]::text[] $$"
    )
    op.execute(
        """
        CREATE FUNCTION core.listing_controls_passed(p_listing uuid) RETURNS boolean
        LANGUAGE sql STABLE AS $$
            WITH latest AS (
                SELECT DISTINCT ON (control_code) control_code, result
                FROM core.listing_control_results
                WHERE listing_id = p_listing
                ORDER BY control_code, id DESC
            )
            SELECT NOT EXISTS (SELECT 1 FROM latest WHERE result <> 'PASSED')
               AND NOT EXISTS (
                   SELECT 1 FROM unnest(core.listing_required_controls()) AS req(code)
                   WHERE NOT EXISTS (
                       SELECT 1 FROM latest l WHERE l.control_code = req.code
                                               AND l.result = 'PASSED'
                   )
               )
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION core.guard_listing_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            consumer_api boolean := pg_has_role(current_user, 'strading_app', 'MEMBER')
                AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER');
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.status <> 'DRAFT' THEN
                    RAISE EXCEPTION 'a listing starts as DRAFT'
                        USING ERRCODE = 'check_violation';
                END IF;
                RETURN NEW;
            END IF;
            -- The price is fixed once the listing leaves DRAFT: its reservation is sized to it.
            IF NEW.price_paise IS DISTINCT FROM OLD.price_paise AND OLD.status <> 'DRAFT' THEN
                RAISE EXCEPTION 'the price of listing % can no longer change', OLD.public_id
                    USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status THEN
                IF OLD.status IN ('SOLD', 'CANCELLED', 'REMOVED') THEN
                    RAISE EXCEPTION 'listing % is closed', OLD.public_id
                        USING ERRCODE = 'check_violation';
                END IF;
                IF consumer_api AND NOT (
                    (OLD.status = 'DRAFT'
                        AND NEW.status IN ('PENDING_CONTROLS', 'PUBLISHED', 'CANCELLED'))
                    OR (OLD.status = 'PENDING_CONTROLS'
                        AND NEW.status IN ('PUBLISHED', 'CANCELLED'))
                    OR (OLD.status = 'PUBLISHED' AND NEW.status IN ('LOCKED', 'CANCELLED'))
                    OR (OLD.status = 'LOCKED' AND NEW.status IN ('PUBLISHED', 'CANCELLED'))
                ) THEN
                    RAISE EXCEPTION 'the consumer API may not change this listing status'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
                IF NEW.status = 'SOLD' AND OLD.status <> 'LOCKED' THEN
                    RAISE EXCEPTION 'only a held listing can be sold'
                        USING ERRCODE = 'check_violation';
                END IF;
                IF NEW.status = 'PUBLISHED' AND NOT core.listing_controls_passed(NEW.id) THEN
                    RAISE EXCEPTION 'listing % has controls that have not passed', NEW.public_id
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_core_listings_status_guard BEFORE INSERT OR UPDATE ON core.listings "
        "FOR EACH ROW EXECUTE FUNCTION core.guard_listing_status()"
    )
    op.execute(
        """
        CREATE FUNCTION core.guard_listing_control_result() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF pg_has_role(current_user, 'strading_app', 'MEMBER')
               AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER')
               AND NEW.control_code = ANY (core.listing_required_controls())
               AND NEW.result <> 'PENDING_CONTROL' THEN
                RAISE EXCEPTION 'the consumer API may not decide control %', NEW.control_code
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_core_listing_control_results_guard BEFORE INSERT "
        "ON core.listing_control_results FOR EACH ROW "
        "EXECUTE FUNCTION core.guard_listing_control_result()"
    )
    for function in FUNCTIONS:
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for function in ("core.listing_required_controls()", "core.listing_controls_passed(uuid)"):
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO {APP}, {ADMIN}, {READONLY}")
    for table in APPEND_ONLY:
        for statement in append_only_guard(table):
            op.execute(statement)


def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


def _grants() -> None:
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
        _grant("SELECT", table, APP, ADMIN, READONLY)
    _grant("SELECT", "ledger.resale_capacity_lot_balances", APP, ADMIN, READONLY)

    # Licences: read-only in P5. P6 grants its finalization writer (D-049 item 7).

    # ---- consumer API: the P5 listing use cases --------------------------------------
    _grant(
        "INSERT (id, public_id, seller_user_id, product_id, product_version_id, listing_type, "
        "source_license_id, licence_type_code, licence_type_policy_version, display_title, "
        "display_description, price_paise, price_policy_version), "
        "UPDATE (status, display_title, display_description, price_paise, price_policy_version, "
        "max_allowed_price_paise_at_publish, capacity_model_snapshot, hold_buyer_user_id, "
        "hold_token, hold_reference, hold_expires_at, held_at, published_at, cancelled_at, "
        "updated_at)",
        "core.listings",
        APP,
    )
    for table in ("core.listing_status_events", "core.listing_control_results"):
        _grant("INSERT", table, APP, ADMIN)
    _grant("INSERT", "ledger.resale_capacity_reservations", APP)
    _grant("INSERT", "ledger.resale_capacity_reservation_closures", APP, ADMIN)

    # ---- admin API (P10) and the P6 finalization: decisions and sale completion -------
    _grant(
        "UPDATE (status, hold_buyer_user_id, hold_token, hold_reference, hold_expires_at, "
        "held_at, published_at, sale_order_id, sold_at, updated_at)",
        "core.listings",
        ADMIN,
    )
    for table in (
        "ledger.resale_capacity_lots",
        "ledger.resale_capacity_consumptions",
        "ledger.resale_capacity_adjustments",
    ):
        _grant("INSERT", table, ADMIN)


def _seed_policies() -> None:
    bind = op.get_bind()
    for key, params, reason in SEEDS:
        existing = bind.execute(
            sa.text("SELECT 1 FROM core.policy_versions WHERE policy_key = :key"), {"key": key}
        ).first()
        if existing is not None:
            continue
        payload = json.dumps(params, sort_keys=True)
        bind.execute(
            sa.text(
                "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
                "approved_by, reason) VALUES (:key, 1, CAST(:params AS jsonb), now(), :actor, "
                ":reason)"
            ),
            {"key": key, "params": payload, "actor": SEED_ACTOR, "reason": reason},
        )
        bind.execute(
            sa.text(
                "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
                "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, "
                "'policy.publish', 'policy', :key, CAST(:after AS jsonb), :reason)"
            ),
            {
                "actor": SEED_ACTOR,
                "key": key,
                "after": json.dumps({"version": 1, "params": params}, sort_keys=True),
                "reason": reason,
            },
        )


def upgrade() -> None:
    _create_licences()
    _create_listings()
    _create_capacity()
    _create_views_and_guards()
    _grants()
    _seed_policies()


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS ledger.resale_capacity_lot_balances")
    for table in reversed(TABLES):
        schema, name = table.split(".")
        op.drop_table(name, schema=schema)
    for function in reversed(FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    # The seeded policy and audit rows stay: both tables are append-only by design.
