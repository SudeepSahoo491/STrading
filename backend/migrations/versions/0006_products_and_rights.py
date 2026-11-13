"""Products, uploads, media results and rights provenance (PDF §5, §6, §13, §44, §72, §73;
D-034, D-047, D-048).

Privileges follow the P2/P3 pattern: no role may DELETE, updates are column-level, and the
consumer API may INSERT only the columns a user can influence, so every status, scan result
and hash takes its database default (D-047 item 11):

* ``strading_app`` (consumer API) creates products, uploads, versions, declarations,
  evidence records and moderation cases. It can never write processing results, accepted
  rights or moderation decisions, and cannot read internal scan details.
* ``strading_media`` (the media-processor, new here, D-034) reads upload work through the
  ``ops.media_events`` view and writes processing results only. It has no access to phone
  data, sessions, tokens or consents.
* ``strading_admin`` (P10) may decide moderation and rights acceptance.

Database guards (D-047 item 14): ``UNKNOWN`` provenance can never be ``ACCEPTED`` (CHECK),
and a trigger refuses ``products.status = 'APPROVED'`` unless the provenance is accepted and
not ``UNKNOWN``. The consumer API role may only move a product from ``DRAFT`` to
``PENDING_MODERATION``, so it can never unfreeze or approve anything.

Seed: the rights-declaration policy ``rights.declarations`` version 1, with the exact master
PDF wording (§6; D-048 item 6, D-047 item 12). Application code reads the policy record and
never hard-codes the texts. The seed is skipped if a version already exists, because policy
rows are append-only and survive a downgrade.

Revision ID: 0006_products_and_rights
Revises: 0005_identity_and_sessions
Create Date: 2026-09-26
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from strading.db import roles
from strading.db.sql_helpers import append_only_guard, owned_by_migrator

revision: str = "0006_products_and_rights"
down_revision: str | None = "0005_identity_and_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP, ADMIN, READONLY, MEDIA = roles.APP, roles.ADMIN, roles.READONLY, roles.MEDIA

PRODUCT_TYPES = (
    "PHOTO",
    "VIDEO",
    "COURSE",
    "EBOOK",
    "PDF",
    "TEMPLATE",
    "GRAPHIC",
    "AUDIO",
    "MUSIC",
    "3D_ASSET",
    "SOFTWARE",
    "OTHER",
)
REJECTION_REASONS = (
    "TYPE_NOT_ALLOWED",
    "TYPE_MISMATCH",
    "SIZE_EXCEEDED",
    "EXECUTABLE_CONTENT",
    "POLYGLOT",
    "ARCHIVE_UNSAFE",
    "CORRUPT",
    "MALWARE_DETECTED",
    "MISSING_OBJECT",
    "PROCESSING_FAILED",
)
TABLES = (
    "core.products",
    "core.uploads",
    "core.product_versions",
    "core.product_files",
    "core.product_fingerprints",
    "core.fingerprint_bands",
    "core.content_match_signals",
    "core.rights_provenance",
    "core.rights_declarations",
    "core.rights_evidence",
    "core.moderation_cases",
    "ops.event_consumptions",
)
# Written once, never changed (GRANTs plus the shared forbid-mutation triggers).
WRITE_ONCE = (
    "core.product_files",
    "core.product_fingerprints",
    "core.fingerprint_bands",
    "core.content_match_signals",
    "core.rights_declarations",
)

# §6, verbatim. The only place the texts exist in code (D-047 item 12, owner clarification 3).
DECLARATION_POLICY_KEY = "rights.declarations"
DECLARATION_TEXTS = {
    "ORIGINAL_CREATION": (
        "I confirm that I created this content myself and own or control the rights "
        "necessary to sell and distribute it through this marketplace."
    ),
    "LICENSED_RESALE": (
        "I acquired a licence that explicitly permits resale/redistribution/transfer."
    ),
}
SEED_ACTOR = "system:migration"
SEED_REASON = "Rights-declaration policy V1 with the master PDF wording (§6; owner decision D-048)"


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _reason_check(table: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
        name=op.f(f"ck_{table}_rejection_reason"),
    )


def _uuid(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _ts(name: str) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def _status(name: str, default: str, length: int = 32) -> sa.Column[object]:
    return sa.Column(
        name, sa.String(length=length), server_default=sa.text(f"'{default}'"), nullable=False
    )


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    target_table = target.split(".")[1]
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target_table}")
    )


def _create_tables() -> None:
    op.create_table(
        "products",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("creator_user_id"),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("product_type", sa.String(length=16), nullable=False),
        sa.Column(
            "tags",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        _uuid("current_version_id", nullable=True),
        sa.Column("licence_type_code", sa.String(length=32), nullable=True),
        sa.Column("original_price_paise", sa.BigInteger(), nullable=True),
        _status("status", "DRAFT"),
        _status("moderation_status", "NOT_SUBMITTED"),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('simple'::regconfig, title || ' ' || description)", persisted=True
            ),
            nullable=True,
        ),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint("public_id", name=op.f("uq_products_public_id")),
        _fk("products", "creator_user_id", "core.users"),
        sa.CheckConstraint(
            _in("product_type", PRODUCT_TYPES), name=op.f("ck_products_product_type")
        ),
        sa.CheckConstraint(
            "category = product_type", name=op.f("ck_products_category_equals_product_type")
        ),
        sa.CheckConstraint(
            _in(
                "status",
                (
                    "DRAFT",
                    "PENDING_MODERATION",
                    "APPROVED",
                    "REJECTED",
                    "SUSPENDED",
                    "FROZEN",
                    "REMOVED",
                ),
            ),
            name=op.f("ck_products_status"),
        ),
        sa.CheckConstraint(
            _in("moderation_status", ("NOT_SUBMITTED", "PENDING", "APPROVED", "REJECTED")),
            name=op.f("ck_products_moderation_status"),
        ),
        sa.CheckConstraint(
            "char_length(btrim(title)) BETWEEN 1 AND 120", name=op.f("ck_products_title_length")
        ),
        sa.CheckConstraint(
            "char_length(description) <= 5000", name=op.f("ck_products_description_length")
        ),
        sa.CheckConstraint("cardinality(tags) <= 10", name=op.f("ck_products_tags_count")),
        sa.CheckConstraint(
            "original_price_paise IS NULL OR original_price_paise > 0",
            name=op.f("ck_products_original_price_positive"),
        ),
        schema="core",
    )
    op.create_index("ix_products_category", "products", ["category"], schema="core")
    op.create_index("ix_products_status", "products", ["status"], schema="core")
    op.create_index(
        "ix_products_licence_type_code", "products", ["licence_type_code"], schema="core"
    )
    op.create_index("ix_products_created_at", "products", ["created_at"], schema="core")
    op.create_index(
        "ix_products_creator_user_id_created_at",
        "products",
        ["creator_user_id", "created_at"],
        schema="core",
    )
    op.create_index(
        "ix_products_search_vector",
        "products",
        ["search_vector"],
        schema="core",
        postgresql_using="gin",
    )
    op.create_index(
        "ix_products_title_trgm",
        "products",
        ["title"],
        schema="core",
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )

    op.create_table(
        "uploads",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("user_id"),
        sa.Column("purpose", sa.String(length=24), nullable=False),
        _uuid("product_id"),
        sa.Column("declared_content_type", sa.String(length=100), nullable=False),
        sa.Column("declared_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("object_key", sa.String(length=128), nullable=False),
        sa.Column("uploads_policy_version", sa.Integer(), nullable=False),
        _status("status", "ISSUED"),
        sa.Column("rejection_reason", sa.String(length=32), nullable=True),
        _now("created_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _ts("claimed_at"),
        _ts("processed_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_uploads")),
        sa.UniqueConstraint("public_id", name=op.f("uq_uploads_public_id")),
        sa.UniqueConstraint("object_key", name=op.f("uq_uploads_object_key")),
        _fk("uploads", "user_id", "core.users"),
        _fk("uploads", "product_id", "core.products"),
        sa.CheckConstraint(
            _in(
                "purpose",
                ("PRODUCT_FILE", "RIGHTS_EVIDENCE", "PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE"),
            ),
            name=op.f("ck_uploads_purpose"),
        ),
        sa.CheckConstraint(
            _in("status", ("ISSUED", "CLEAN", "REJECTED", "FAILED")),
            name=op.f("ck_uploads_status"),
        ),
        sa.CheckConstraint(
            "declared_size_bytes > 0", name=op.f("ck_uploads_declared_size_positive")
        ),
        _reason_check("uploads"),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_uploads_expiry_after_creation")
        ),
        schema="core",
    )
    op.create_index("ix_uploads_product_id", "uploads", ["product_id"], schema="core")
    op.create_index(
        "ix_uploads_user_id_created_at", "uploads", ["user_id", "created_at"], schema="core"
    )

    op.create_table(
        "product_versions",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("product_id"),
        sa.Column("version_no", sa.Integer(), nullable=False),
        _uuid("upload_id"),
        _status("status", "PROCESSING"),
        sa.Column("rejection_reason", sa.String(length=32), nullable=True),
        sa.Column("file_hash_sha256", sa.String(length=64), nullable=True),
        _now("created_at"),
        _ts("processed_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_versions")),
        sa.UniqueConstraint("public_id", name=op.f("uq_product_versions_public_id")),
        sa.UniqueConstraint("upload_id", name=op.f("uq_product_versions_upload_id")),
        sa.UniqueConstraint(
            "product_id", "version_no", name=op.f("uq_product_versions_product_id_version_no")
        ),
        _fk("product_versions", "product_id", "core.products"),
        _fk("product_versions", "upload_id", "core.uploads"),
        sa.CheckConstraint("version_no >= 1", name=op.f("ck_product_versions_version_no_positive")),
        sa.CheckConstraint(
            _in("status", ("PROCESSING", "READY", "REJECTED", "FAILED")),
            name=op.f("ck_product_versions_status"),
        ),
        _reason_check("product_versions"),
        sa.CheckConstraint(
            "file_hash_sha256 IS NULL OR file_hash_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_product_versions_file_hash_format"),
        ),
        sa.CheckConstraint(
            "(status = 'READY') = (file_hash_sha256 IS NOT NULL)",
            name=op.f("ck_product_versions_ready_has_hash"),
        ),
        schema="core",
    )
    op.create_foreign_key(
        op.f("fk_products_current_version_id_product_versions"),
        "products",
        "product_versions",
        ["current_version_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )

    op.create_table(
        "product_files",
        _uuid("id"),
        _uuid("product_version_id"),
        sa.Column("role", sa.String(length=16), nullable=False),
        _uuid("upload_id", nullable=True),
        sa.Column("bucket", sa.String(length=63), nullable=False),
        sa.Column("object_key", sa.String(length=256), nullable=False),
        sa.Column("mime_type_detected", sa.String(length=100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("scan_status", sa.String(length=16), nullable=False),
        sa.Column("rejection_reason", sa.String(length=32), nullable=True),
        sa.Column("scan_detail", sa.Text(), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_files")),
        _fk("product_files", "product_version_id", "core.product_versions"),
        _fk("product_files", "upload_id", "core.uploads"),
        sa.CheckConstraint(
            _in("role", ("ORIGINAL", "PREVIEW")), name=op.f("ck_product_files_role")
        ),
        sa.CheckConstraint(
            _in("status", ("PENDING", "CLEAN", "REJECTED", "FAILED")),
            name=op.f("ck_product_files_status"),
        ),
        sa.CheckConstraint(
            _in("scan_status", ("PENDING", "CLEAN", "INFECTED", "ERROR", "NOT_SCANNED")),
            name=op.f("ck_product_files_scan_status"),
        ),
        _reason_check("product_files"),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_product_files_sha256_format"),
        ),
        sa.CheckConstraint(
            "role = 'PREVIEW' OR upload_id IS NOT NULL",
            name=op.f("ck_product_files_original_has_upload"),
        ),
        sa.CheckConstraint(
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
            name=op.f("ck_product_files_clean_is_scanned"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_product_files_product_version_id",
        "product_files",
        ["product_version_id"],
        schema="core",
    )
    op.create_index("ix_product_files_sha256", "product_files", ["sha256"], schema="core")
    op.create_index(
        "uq_product_files_upload_id_original",
        "product_files",
        ["upload_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("role = 'ORIGINAL'"),
    )

    op.create_table(
        "product_fingerprints",
        _uuid("id"),
        _uuid("product_file_id"),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("value", sa.String(length=64), nullable=False),
        sa.Column("value_int", sa.BigInteger(), nullable=True),
        sa.Column("frame_index", sa.SmallInteger(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_fingerprints")),
        _fk("product_fingerprints", "product_file_id", "core.product_files"),
        sa.UniqueConstraint(
            "product_file_id",
            "kind",
            "frame_index",
            name=op.f("uq_product_fingerprints_product_file_id_kind_frame_index"),
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            _in("kind", ("SHA256", "PHASH", "AUDIO_CHROMAPRINT", "VIDEO_FRAME_PHASH")),
            name=op.f("ck_product_fingerprints_kind"),
        ),
        sa.CheckConstraint(
            "(kind IN ('PHASH', 'VIDEO_FRAME_PHASH')) = (value_int IS NOT NULL)",
            name=op.f("ck_product_fingerprints_phash_has_int"),
        ),
        sa.CheckConstraint(
            "(kind = 'VIDEO_FRAME_PHASH') = (frame_index IS NOT NULL)",
            name=op.f("ck_product_fingerprints_frame_index"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_product_fingerprints_kind_value",
        "product_fingerprints",
        ["kind", "value"],
        schema="core",
    )

    op.create_table(
        "fingerprint_bands",
        _uuid("fingerprint_id"),
        sa.Column("band_no", sa.SmallInteger(), nullable=False),
        sa.Column("band_value", sa.SmallInteger(), nullable=False),
        sa.PrimaryKeyConstraint("fingerprint_id", "band_no", name=op.f("pk_fingerprint_bands")),
        sa.ForeignKeyConstraint(
            ["fingerprint_id"],
            ["core.product_fingerprints.id"],
            name=op.f("fk_fingerprint_bands_fingerprint_id_product_fingerprints"),
        ),
        sa.CheckConstraint("band_no BETWEEN 0 AND 7", name=op.f("ck_fingerprint_bands_band_no")),
        sa.CheckConstraint(
            "band_value BETWEEN 0 AND 255", name=op.f("ck_fingerprint_bands_band_value")
        ),
        schema="core",
    )
    op.create_index(
        "ix_fingerprint_bands_band_no_band_value",
        "fingerprint_bands",
        ["band_no", "band_value"],
        schema="core",
    )

    op.create_table(
        "content_match_signals",
        _uuid("id"),
        _uuid("product_file_id"),
        _uuid("matched_product_file_id"),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("distance", sa.SmallInteger(), nullable=False),
        sa.Column("same_creator", sa.Boolean(), nullable=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_match_signals")),
        sa.ForeignKeyConstraint(
            ["product_file_id"],
            ["core.product_files.id"],
            name=op.f("fk_content_match_signals_product_file_id_product_files"),
        ),
        sa.ForeignKeyConstraint(
            ["matched_product_file_id"],
            ["core.product_files.id"],
            name=op.f("fk_content_match_signals_matched_product_file_id_product_files"),
        ),
        sa.UniqueConstraint(
            "product_file_id",
            "matched_product_file_id",
            "kind",
            name=op.f("uq_content_match_signals_file_match_kind"),
        ),
        sa.CheckConstraint(
            _in("kind", ("EXACT_SHA256", "NEAR_PHASH", "EXACT_AUDIO", "NEAR_VIDEO_FRAME")),
            name=op.f("ck_content_match_signals_kind"),
        ),
        sa.CheckConstraint(
            "distance >= 0", name=op.f("ck_content_match_signals_distance_non_negative")
        ),
        sa.CheckConstraint(
            "product_file_id <> matched_product_file_id",
            name=op.f("ck_content_match_signals_not_self"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_content_match_signals_matched_product_file_id",
        "content_match_signals",
        ["matched_product_file_id"],
        schema="core",
    )

    op.create_table(
        "rights_provenance",
        _uuid("id"),
        _uuid("product_id"),
        _uuid("creator_user_id"),
        _uuid("current_rights_holder_user_id"),
        _status("origin_type", "UNKNOWN"),
        _uuid("current_declaration_id", nullable=True),
        _status("verification_status", "PENDING"),
        _status("evidence_status", "NONE"),
        sa.Column("original_file_hash", sa.String(length=64), nullable=True),
        sa.Column("claimed_resale_allowed", sa.Boolean(), nullable=True),
        sa.Column("claimed_transfer_allowed", sa.Boolean(), nullable=True),
        sa.Column("external_rights_holder", sa.String(length=200), nullable=True),
        sa.Column("external_licence_id", sa.String(length=200), nullable=True),
        sa.Column("external_licence_name", sa.String(length=200), nullable=True),
        sa.Column("external_licence_expires_at", sa.Date(), nullable=True),
        sa.Column("resale_allowed", sa.Boolean(), nullable=True),
        sa.Column("transfer_allowed", sa.Boolean(), nullable=True),
        sa.Column("derivative_creation_allowed", sa.Boolean(), nullable=True),
        sa.Column("derivative_resale_allowed", sa.Boolean(), nullable=True),
        sa.Column("licence_type_code", sa.String(length=32), nullable=True),
        _uuid("source_license_id", nullable=True),
        _uuid("parent_product_id", nullable=True),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rights_provenance")),
        sa.UniqueConstraint("product_id", name=op.f("uq_rights_provenance_product_id")),
        _fk("rights_provenance", "product_id", "core.products"),
        _fk("rights_provenance", "creator_user_id", "core.users"),
        _fk("rights_provenance", "current_rights_holder_user_id", "core.users"),
        _fk("rights_provenance", "parent_product_id", "core.products"),
        sa.CheckConstraint(
            _in(
                "origin_type",
                ("ORIGINAL_CREATION", "LICENSED_RESALE", "PLATFORM_CREATED", "UNKNOWN"),
            ),
            name=op.f("ck_rights_provenance_origin_type"),
        ),
        sa.CheckConstraint(
            _in("verification_status", ("PENDING", "ACCEPTED", "REJECTED", "NEEDS_EVIDENCE")),
            name=op.f("ck_rights_provenance_verification_status"),
        ),
        sa.CheckConstraint(
            _in("evidence_status", ("NONE", "SUBMITTED", "ACCEPTED", "REJECTED")),
            name=op.f("ck_rights_provenance_evidence_status"),
        ),
        sa.CheckConstraint(
            "NOT (origin_type = 'UNKNOWN' AND verification_status = 'ACCEPTED')",
            name=op.f("ck_rights_provenance_unknown_never_accepted"),
        ),
        sa.CheckConstraint(
            "parent_product_id IS NULL OR parent_product_id <> product_id",
            name=op.f("ck_rights_provenance_not_own_parent"),
        ),
        sa.CheckConstraint(
            "original_file_hash IS NULL OR original_file_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_rights_provenance_original_file_hash_format"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_rights_provenance_parent_product_id",
        "rights_provenance",
        ["parent_product_id"],
        schema="core",
    )

    op.create_table(
        "rights_declarations",
        _uuid("id"),
        _uuid("provenance_id"),
        _uuid("product_id"),
        _uuid("user_id"),
        sa.Column("origin_type", sa.String(length=32), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("text_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "claims", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rights_declarations")),
        _fk("rights_declarations", "provenance_id", "core.rights_provenance"),
        _fk("rights_declarations", "product_id", "core.products"),
        _fk("rights_declarations", "user_id", "core.users"),
        sa.CheckConstraint(
            _in("origin_type", ("ORIGINAL_CREATION", "LICENSED_RESALE")),
            name=op.f("ck_rights_declarations_origin_type"),
        ),
        sa.CheckConstraint(
            "policy_version >= 1", name=op.f("ck_rights_declarations_policy_version_positive")
        ),
        sa.CheckConstraint(
            "text_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_rights_declarations_text_sha256_format")
        ),
        schema="core",
    )
    op.create_index(
        "ix_rights_declarations_provenance_id",
        "rights_declarations",
        ["provenance_id"],
        schema="core",
    )
    op.create_foreign_key(
        op.f("fk_rights_provenance_current_declaration_id_rights_declarations"),
        "rights_provenance",
        "rights_declarations",
        ["current_declaration_id"],
        ["id"],
        source_schema="core",
        referent_schema="core",
    )

    op.create_table(
        "rights_evidence",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=16), nullable=False),
        _uuid("provenance_id"),
        _uuid("product_id"),
        _uuid("submitted_by_user_id"),
        _uuid("upload_id"),
        sa.Column("evidence_type", sa.String(length=24), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        _uuid("supersedes_id", nullable=True),
        sa.Column("bucket", sa.String(length=63), nullable=True),
        sa.Column("object_key", sa.String(length=256), nullable=True),
        sa.Column("mime_type_detected", sa.String(length=100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        _status("status", "PENDING", 16),
        _status("scan_status", "PENDING", 16),
        sa.Column("rejection_reason", sa.String(length=32), nullable=True),
        sa.Column("scan_detail", sa.Text(), nullable=True),
        _status("review_status", "PENDING", 16),
        sa.Column("reviewed_by_admin_id", sa.String(length=32), nullable=True),
        _ts("reviewed_at"),
        _now("created_at"),
        _ts("processed_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rights_evidence")),
        sa.UniqueConstraint("public_id", name=op.f("uq_rights_evidence_public_id")),
        sa.UniqueConstraint("upload_id", name=op.f("uq_rights_evidence_upload_id")),
        sa.UniqueConstraint("supersedes_id", name=op.f("uq_rights_evidence_supersedes_id")),
        sa.UniqueConstraint(
            "provenance_id", "version_no", name=op.f("uq_rights_evidence_provenance_id_version_no")
        ),
        _fk("rights_evidence", "provenance_id", "core.rights_provenance"),
        _fk("rights_evidence", "product_id", "core.products"),
        _fk("rights_evidence", "submitted_by_user_id", "core.users"),
        _fk("rights_evidence", "upload_id", "core.uploads"),
        _fk("rights_evidence", "supersedes_id", "core.rights_evidence"),
        sa.CheckConstraint(
            _in(
                "evidence_type",
                (
                    "LICENCE_DOCUMENT",
                    "PURCHASE_RECEIPT",
                    "SOURCE_FILE",
                    "PROJECT_FILE",
                    "CREATION_METADATA",
                    "EARLIER_VERSION",
                    "OTHER",
                ),
            ),
            name=op.f("ck_rights_evidence_evidence_type"),
        ),
        sa.CheckConstraint(
            _in("status", ("PENDING", "CLEAN", "REJECTED", "FAILED")),
            name=op.f("ck_rights_evidence_status"),
        ),
        sa.CheckConstraint(
            _in("scan_status", ("PENDING", "CLEAN", "INFECTED", "ERROR", "NOT_SCANNED")),
            name=op.f("ck_rights_evidence_scan_status"),
        ),
        sa.CheckConstraint(
            _in("review_status", ("PENDING", "ACCEPTED", "REJECTED")),
            name=op.f("ck_rights_evidence_review_status"),
        ),
        _reason_check("rights_evidence"),
        sa.CheckConstraint("version_no >= 1", name=op.f("ck_rights_evidence_version_no_positive")),
        sa.CheckConstraint(
            "sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_rights_evidence_sha256_format"),
        ),
        sa.CheckConstraint(
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
            name=op.f("ck_rights_evidence_clean_is_scanned"),
        ),
        schema="core",
    )
    op.create_index(
        "ix_rights_evidence_product_id", "rights_evidence", ["product_id"], schema="core"
    )

    op.create_table(
        "moderation_cases",
        _uuid("id"),
        sa.Column("public_id", sa.String(length=20), nullable=False),
        sa.Column("subject_type", sa.String(length=16), nullable=False),
        _uuid("product_id", nullable=True),
        _uuid("listing_id", nullable=True),
        sa.Column("reason", sa.String(length=32), nullable=False),
        _status("status", "OPEN", 16),
        sa.Column(
            "risk_summary",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("assigned_admin_id", sa.String(length=32), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=True),
        _ts("decided_at"),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_moderation_cases")),
        sa.UniqueConstraint("public_id", name=op.f("uq_moderation_cases_public_id")),
        _fk("moderation_cases", "product_id", "core.products"),
        sa.CheckConstraint(
            _in("subject_type", ("PRODUCT", "LISTING")),
            name=op.f("ck_moderation_cases_subject_type"),
        ),
        sa.CheckConstraint(
            _in("reason", ("PRE_PUBLICATION_REVIEW",)), name=op.f("ck_moderation_cases_reason")
        ),
        sa.CheckConstraint(
            _in("status", ("OPEN", "IN_REVIEW", "CLOSED")), name=op.f("ck_moderation_cases_status")
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('APPROVED', 'REJECTED')",
            name=op.f("ck_moderation_cases_decision"),
        ),
        sa.CheckConstraint(
            "subject_type <> 'PRODUCT' OR product_id IS NOT NULL",
            name=op.f("ck_moderation_cases_product_subject"),
        ),
        schema="core",
    )
    op.create_index(
        "uq_moderation_cases_product_id_open",
        "moderation_cases",
        ["product_id"],
        unique=True,
        schema="core",
        postgresql_where=sa.text("status <> 'CLOSED'"),
    )

    op.create_table(
        "event_consumptions",
        sa.Column("consumer", sa.String(length=64), nullable=False),
        _uuid("event_id"),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        _uuid("lease_token", nullable=True),
        _ts("lease_expires_at"),
        sa.Column("last_error_type", sa.String(length=64), nullable=True),
        _now("created_at"),
        _now("updated_at"),
        _ts("completed_at"),
        sa.PrimaryKeyConstraint("consumer", "event_id", name=op.f("pk_event_consumptions")),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["ops.outbox_events.id"],
            name=op.f("fk_event_consumptions_event_id_outbox_events"),
        ),
        sa.CheckConstraint(
            "status IN ('PROCESSING', 'DONE', 'FAILED')", name=op.f("ck_event_consumptions_status")
        ),
        sa.CheckConstraint("attempts >= 1", name=op.f("ck_event_consumptions_attempts_positive")),
        schema="ops",
    )
    op.create_index(
        "ix_outbox_events_upload_received",
        "outbox_events",
        ["created_at"],
        schema="ops",
        postgresql_where=sa.text("event_type = 'upload.received'"),
    )


def _create_guards() -> None:
    # Publication guard + consumer-API transition guard on products (D-047 item 14).
    op.execute(
        """
        CREATE FUNCTION core.guard_product_status() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND pg_has_role(current_user, 'strading_app', 'MEMBER')
               AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER') THEN
                IF NEW.status IS DISTINCT FROM OLD.status
                   AND NOT (OLD.status = 'DRAFT' AND NEW.status = 'PENDING_MODERATION') THEN
                    RAISE EXCEPTION 'the consumer API may not change this product status'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
                IF NEW.moderation_status IS DISTINCT FROM OLD.moderation_status
                   AND NOT (OLD.moderation_status = 'NOT_SUBMITTED'
                            AND NEW.moderation_status = 'PENDING') THEN
                    RAISE EXCEPTION 'the consumer API may not change the moderation status'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
            END IF;
            IF NEW.status = 'APPROVED' AND NOT EXISTS (
                SELECT 1 FROM core.rights_provenance p
                WHERE p.product_id = NEW.id
                  AND p.origin_type <> 'UNKNOWN'
                  AND p.verification_status = 'ACCEPTED'
            ) THEN
                RAISE EXCEPTION 'product % cannot be approved without accepted rights provenance',
                    NEW.public_id USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_core_products_status_guard BEFORE INSERT OR UPDATE ON core.products "
        "FOR EACH ROW EXECUTE FUNCTION core.guard_product_status()"
    )
    # The consumer API may only record a declarable origin and "evidence submitted".
    op.execute(
        """
        CREATE FUNCTION core.guard_provenance_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF pg_has_role(current_user, 'strading_app', 'MEMBER')
               AND NOT pg_has_role(current_user, 'strading_admin', 'MEMBER') THEN
                IF NEW.origin_type IS DISTINCT FROM OLD.origin_type
                   AND NEW.origin_type NOT IN ('ORIGINAL_CREATION', 'LICENSED_RESALE') THEN
                    RAISE EXCEPTION 'the consumer API may not set this origin type'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
                IF NEW.evidence_status IS DISTINCT FROM OLD.evidence_status
                   AND NEW.evidence_status <> 'SUBMITTED' THEN
                    RAISE EXCEPTION 'the consumer API may not set this evidence status'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER trg_core_rights_provenance_update_guard BEFORE UPDATE "
        "ON core.rights_provenance FOR EACH ROW EXECUTE FUNCTION core.guard_provenance_update()"
    )
    for function in ("core.guard_product_status()", "core.guard_provenance_update()"):
        op.execute(owned_by_migrator("FUNCTION", function))
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for table in WRITE_ONCE:
        for statement in append_only_guard(table):
            op.execute(statement)

    # The worker reads only upload work, never the rest of the outbox (D-047 item 11).
    op.execute(
        "CREATE VIEW ops.media_events AS SELECT id, aggregate_type, aggregate_id, event_type, "
        "payload, correlation_id, created_at FROM ops.outbox_events "
        "WHERE event_type = 'upload.received'"
    )
    op.execute(owned_by_migrator("VIEW", "ops.media_events"))
    op.execute("REVOKE ALL ON ops.media_events FROM PUBLIC")


def _grant(privileges: str, table: str, *grantees: str) -> None:
    op.execute(f"GRANT {privileges} ON {table} TO {', '.join(grantees)}")


def _grants() -> None:
    op.execute(
        "DO $$ BEGIN "  # nosec B608 - constant identifiers only, no user input
        f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{MEDIA}') THEN "
        f"CREATE ROLE {MEDIA} NOLOGIN; END IF; END $$"
    )
    for schema in ("core", "ops", "audit"):
        op.execute(f"GRANT USAGE ON SCHEMA {schema} TO {MEDIA}")
    for table in TABLES:
        op.execute(owned_by_migrator("TABLE", table))
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")

    # ---- consumer API: user-influenced columns only; defaults for every result ----------
    _grant(
        "SELECT, INSERT (id, public_id, creator_user_id, title, description, category, "
        "product_type, tags), UPDATE (current_version_id, status, moderation_status, updated_at)",
        "core.products",
        APP,
    )
    _grant(
        "SELECT, INSERT (id, public_id, user_id, purpose, product_id, declared_content_type, "
        "declared_size_bytes, object_key, uploads_policy_version, expires_at), "
        "UPDATE (claimed_at)",
        "core.uploads",
        APP,
    )
    _grant(
        "SELECT, INSERT (id, public_id, product_id, version_no, upload_id)",
        "core.product_versions",
        APP,
    )
    file_columns = (
        "id, product_version_id, role, upload_id, bucket, object_key, mime_type_detected, "
        "size_bytes, sha256, status, scan_status, rejection_reason, created_at"
    )
    _grant(f"SELECT ({file_columns})", "core.product_files", APP, READONLY)
    fingerprint_columns = "id, product_file_id, kind, value, value_int, frame_index, created_at"
    _grant(f"SELECT ({fingerprint_columns})", "core.product_fingerprints", APP, READONLY)
    _grant("SELECT", "core.content_match_signals", APP)
    _grant(
        "SELECT, INSERT (id, product_id, creator_user_id, current_rights_holder_user_id), "
        "UPDATE (origin_type, current_declaration_id, evidence_status, original_file_hash, "
        "claimed_resale_allowed, claimed_transfer_allowed, external_rights_holder, "
        "external_licence_id, external_licence_name, external_licence_expires_at, updated_at)",
        "core.rights_provenance",
        APP,
    )
    _grant("SELECT, INSERT", "core.rights_declarations", APP)
    evidence_columns = (
        "id, public_id, provenance_id, product_id, submitted_by_user_id, upload_id, "
        "evidence_type, version_no, supersedes_id, bucket, object_key, mime_type_detected, "
        "size_bytes, sha256, status, scan_status, rejection_reason, review_status, "
        "reviewed_by_admin_id, reviewed_at, created_at, processed_at"
    )
    _grant(
        f"SELECT ({evidence_columns}), INSERT (id, public_id, provenance_id, product_id, "
        "submitted_by_user_id, upload_id, evidence_type, version_no, supersedes_id)",
        "core.rights_evidence",
        APP,
    )
    _grant(
        "SELECT, INSERT (id, public_id, subject_type, product_id, reason, risk_summary)",
        "core.moderation_cases",
        APP,
    )

    # ---- admin API (P10): decisions only -------------------------------------------------
    for table in TABLES:
        _grant("SELECT", table, ADMIN)
    _grant(
        "UPDATE (status, moderation_status, licence_type_code, updated_at)", "core.products", ADMIN
    )
    _grant(
        "UPDATE (verification_status, evidence_status, resale_allowed, transfer_allowed, "
        "derivative_creation_allowed, derivative_resale_allowed, licence_type_code, updated_at)",
        "core.rights_provenance",
        ADMIN,
    )
    _grant(
        "UPDATE (review_status, reviewed_by_admin_id, reviewed_at)", "core.rights_evidence", ADMIN
    )
    _grant(
        "UPDATE (status, assigned_admin_id, decision, decided_at)", "core.moderation_cases", ADMIN
    )

    # ---- reporting: everything except internal scan and fingerprint details --------------
    for table in (
        "core.products",
        "core.uploads",
        "core.product_versions",
        "core.fingerprint_bands",
        "core.content_match_signals",
        "core.rights_provenance",
        "core.rights_declarations",
        "core.moderation_cases",
        "ops.event_consumptions",
    ):
        _grant("SELECT", table, READONLY)
    _grant(f"SELECT ({evidence_columns})", "core.rights_evidence", READONLY)

    # ---- media-processor: processing results only ----------------------------------------
    _grant("SELECT", "ops.media_events", MEDIA)
    _grant(
        "SELECT, INSERT, UPDATE (status, attempts, lease_token, lease_expires_at, "
        "last_error_type, updated_at, completed_at)",
        "ops.event_consumptions",
        MEDIA,
    )
    _grant("INSERT", "ops.outbox_events", MEDIA)
    _grant("INSERT", "audit.audit_logs", MEDIA)
    _grant("SELECT", "core.policy_versions", MEDIA)
    _grant("SELECT (id, public_id)", "core.users", MEDIA)
    _grant("SELECT (id, public_id, creator_user_id, product_type)", "core.products", MEDIA)
    _grant("SELECT, UPDATE (status, rejection_reason, processed_at)", "core.uploads", MEDIA)
    _grant(
        "SELECT, UPDATE (status, rejection_reason, file_hash_sha256, processed_at)",
        "core.product_versions",
        MEDIA,
    )
    for table in (
        "core.product_files",
        "core.product_fingerprints",
        "core.fingerprint_bands",
        "core.content_match_signals",
    ):
        _grant("SELECT, INSERT", table, MEDIA)
    _grant(
        "SELECT, UPDATE (bucket, object_key, mime_type_detected, size_bytes, sha256, status, "
        "scan_status, rejection_reason, scan_detail, processed_at)",
        "core.rights_evidence",
        MEDIA,
    )


def _seed_declaration_policy() -> None:
    bind = op.get_bind()
    existing = bind.execute(
        sa.text("SELECT 1 FROM core.policy_versions WHERE policy_key = :key"),
        {"key": DECLARATION_POLICY_KEY},
    ).first()
    if existing is not None:
        return
    params = json.dumps({"texts": DECLARATION_TEXTS}, sort_keys=True)
    bind.execute(
        sa.text(
            "INSERT INTO core.policy_versions (policy_key, version, params, effective_from, "
            "approved_by, reason) VALUES (:key, 1, CAST(:params AS jsonb), now(), :actor, :reason)"
        ),
        {
            "key": DECLARATION_POLICY_KEY,
            "params": params,
            "actor": SEED_ACTOR,
            "reason": SEED_REASON,
        },
    )
    bind.execute(
        sa.text(
            "INSERT INTO audit.audit_logs (actor_type, actor_id, action, resource_type, "
            "resource_id, after_snapshot, reason) VALUES ('SYSTEM', :actor, 'policy.publish', "
            "'policy', :key, CAST(:after AS jsonb), :reason)"
        ),
        {
            "actor": SEED_ACTOR,
            "key": DECLARATION_POLICY_KEY,
            "after": json.dumps({"version": 1, "params": json.loads(params)}, sort_keys=True),
            "reason": SEED_REASON,
        },
    )


def upgrade() -> None:
    # pg_trgm is a trusted extension (like citext): title similarity search (§27).
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    _create_tables()
    _create_guards()
    _grants()
    _seed_declaration_policy()


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS ops.media_events")
    op.drop_index("ix_outbox_events_upload_received", table_name="outbox_events", schema="ops")
    op.drop_table("event_consumptions", schema="ops")
    op.drop_constraint(
        op.f("fk_rights_provenance_current_declaration_id_rights_declarations"),
        "rights_provenance",
        schema="core",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_products_current_version_id_product_versions"),
        "products",
        schema="core",
        type_="foreignkey",
    )
    for table in reversed(TABLES[:-1]):
        schema, name = table.split(".")
        op.drop_table(name, schema=schema)
    op.execute("DROP FUNCTION IF EXISTS core.guard_product_status()")
    op.execute("DROP FUNCTION IF EXISTS core.guard_provenance_update()")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
    # The media role stays (roles are cluster-wide, D-041), and so do the policy and audit
    # rows written by the seed: both tables are append-only by design.
    op.execute(f"REVOKE ALL ON core.policy_versions FROM {MEDIA}")
    op.execute(f"REVOKE ALL ON ops.outbox_events FROM {MEDIA}")
    op.execute(f"REVOKE ALL ON audit.audit_logs FROM {MEDIA}")
    op.execute(f"REVOKE ALL ON core.users FROM {MEDIA}")
    for schema in ("core", "ops", "audit"):
        op.execute(f"REVOKE USAGE ON SCHEMA {schema} FROM {MEDIA}")
