"""Products, uploads, media results and rights provenance (PDF §5, §6, §13, §44, §73; P4).

Who writes what (the grants in migration 0006 enforce it, D-047 items 2 and 11):

* The **consumer API** creates products, uploads, versions, declarations, evidence records
  and moderation cases. It inserts only the columns a user may influence: every status,
  scan result and hash takes its database default, so the API role can never mark anything
  clean, approved or accepted.
* The **media-processor** (``strading_media``) writes processing results only: file rows,
  fingerprints, match signals and the status of uploads, versions and evidence.
* The **admin API** (P10) decides moderation and rights acceptance.

``UNKNOWN`` origin can never be published: the service refuses it, a ``CHECK`` forbids
``UNKNOWN`` + ``ACCEPTED`` provenance, and a trigger refuses ``products.status = 'APPROVED'``
unless the provenance is accepted and not ``UNKNOWN``.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from strading.db.base import Base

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
PRODUCT_STATUSES = (
    "DRAFT",
    "PENDING_MODERATION",
    "APPROVED",
    "REJECTED",
    "SUSPENDED",
    "FROZEN",
    "REMOVED",
    "RETIRED",  # D-156: ended by (or for) its seller; buyers keep every right already granted
)
# A product whose granted rights still work: approved, or retired by its seller (D-156). Only
# ``APPROVED`` may be listed by its creator; ``REMOVED`` (a take-down) stops access too.
LIVE_PRODUCT_STATUSES = ("APPROVED", "RETIRED")
RETIRE_REASONS = (
    "SELLER_DELETED",
    "LISTING_CANCELLED",
    "LISTING_UNSOLD",
    "BUYER_CANCELLATIONS",
    "DRAFT_EXPIRED",
)
MODERATION_STATUSES = ("NOT_SUBMITTED", "PENDING", "APPROVED", "REJECTED")
VERSION_STATUSES = ("PROCESSING", "READY", "REJECTED", "FAILED")
UPLOAD_PURPOSES = (
    "PRODUCT_FILE",
    "RIGHTS_EVIDENCE",
    "PAYMENT_EVIDENCE",
    "ADDITIONAL_EVIDENCE",
    "PAYMENT_QR",  # P6: a seller's UPI QR code image (D-062 item 2)
    "SUPPORT_ATTACHMENT",  # P9: support-message and report attachments (D-078)
    "REFUND_EVIDENCE",  # P9: the seller's refund evidence (§64, D-078)
)
PRODUCT_UPLOAD_PURPOSES = ("PRODUCT_FILE", "RIGHTS_EVIDENCE")
ORDER_UPLOAD_PURPOSES = ("PAYMENT_EVIDENCE", "ADDITIONAL_EVIDENCE", "REFUND_EVIDENCE")
UPLOAD_STATUSES = ("ISSUED", "CLEAN", "REJECTED", "FAILED")
FILE_ROLES = ("ORIGINAL", "PREVIEW")
FILE_STATUSES = ("PENDING", "CLEAN", "REJECTED", "FAILED")
SCAN_STATUSES = ("PENDING", "CLEAN", "INFECTED", "ERROR", "NOT_SCANNED")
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
FINGERPRINT_KINDS = ("SHA256", "PHASH", "AUDIO_CHROMAPRINT", "VIDEO_FRAME_PHASH")
MATCH_KINDS = ("EXACT_SHA256", "NEAR_PHASH", "EXACT_AUDIO", "NEAR_VIDEO_FRAME")
ORIGIN_TYPES = ("ORIGINAL_CREATION", "LICENSED_RESALE", "PLATFORM_CREATED", "UNKNOWN")
DECLARABLE_ORIGINS = ("ORIGINAL_CREATION", "LICENSED_RESALE")
VERIFICATION_STATUSES = ("PENDING", "ACCEPTED", "REJECTED", "NEEDS_EVIDENCE")
EVIDENCE_STATUSES = ("NONE", "SUBMITTED", "ACCEPTED", "REJECTED")
EVIDENCE_TYPES = (
    "LICENCE_DOCUMENT",
    "PURCHASE_RECEIPT",
    "SOURCE_FILE",
    "PROJECT_FILE",
    "CREATION_METADATA",
    "EARLIER_VERSION",
    "OTHER",
)
REVIEW_STATUSES = ("PENDING", "ACCEPTED", "REJECTED")
MODERATION_SUBJECTS = ("PRODUCT", "LISTING")
MODERATION_REASONS = ("PRE_PUBLICATION_REVIEW",)
MODERATION_CASE_STATUSES = ("OPEN", "IN_REVIEW", "CLOSED")
MODERATION_DECISIONS = ("APPROVED", "REJECTED")

# Engineering defaults (D-047 item 2).
TITLE_MAX = 120
DESCRIPTION_MAX = 5000
TAGS_MAX = 10
TAG_MAX = 30
EXTERNAL_TEXT_MAX = 200


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _status(default: str, length: int = 32) -> Mapped[str]:
    # A plain string default is rendered by SQLAlchemy as a quoted literal: DEFAULT 'DRAFT'.
    return mapped_column(String(length), server_default=default)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(_in("product_type", PRODUCT_TYPES), name="product_type"),
        # D-048 item 5: the V1 category vocabulary equals the product-type vocabulary.
        CheckConstraint("category = product_type", name="category_equals_product_type"),
        CheckConstraint(_in("status", PRODUCT_STATUSES), name="status"),
        CheckConstraint(
            "(status = 'RETIRED') = (retired_at IS NOT NULL) "
            "AND (retired_at IS NULL) = (retired_reason IS NULL) "
            f"AND (retired_reason IS NULL OR {_in('retired_reason', RETIRE_REASONS)})",
            name="retired",
        ),
        CheckConstraint(_in("moderation_status", MODERATION_STATUSES), name="moderation_status"),
        CheckConstraint(
            f"char_length(btrim(title)) BETWEEN 1 AND {TITLE_MAX}", name="title_length"
        ),
        CheckConstraint(
            f"char_length(description) <= {DESCRIPTION_MAX}", name="description_length"
        ),
        CheckConstraint(f"cardinality(tags) <= {TAGS_MAX}", name="tags_count"),
        CheckConstraint(
            "original_price_paise IS NULL OR original_price_paise > 0",
            name="original_price_positive",
        ),
        Index("ix_products_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_products_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        Index("ix_products_creator_user_id_created_at", "creator_user_id", "created_at"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    creator_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    title: Mapped[str] = mapped_column(String(TITLE_MAX))
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    category: Mapped[str] = mapped_column(String(16), index=True)
    product_type: Mapped[str] = mapped_column(String(16))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("core.product_versions.id", use_alter=True),
    )
    # D-048 item 4: a versioned platform licence-type code, never free text. Unset in P4.
    licence_type_code: Mapped[str | None] = mapped_column(String(32), index=True)
    original_price_paise: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = _status("DRAFT")
    moderation_status: Mapped[str] = _status("NOT_SUBMITTED")
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_reason: Mapped[str | None] = mapped_column(String(32))
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('simple'::regconfig, title || ' ' || description)", persisted=True),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = _now()


# status also gets a plain index (§27).
Index("ix_products_status", Product.status)


class ProductVersion(Base):
    __tablename__ = "product_versions"
    __table_args__ = (
        UniqueConstraint("product_id", "version_no"),
        CheckConstraint("version_no >= 1", name="version_no_positive"),
        CheckConstraint(_in("status", VERSION_STATUSES), name="status"),
        CheckConstraint(
            f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
            name="rejection_reason",
        ),
        CheckConstraint(
            "file_hash_sha256 IS NULL OR file_hash_sha256 ~ '^[0-9a-f]{64}$'",
            name="file_hash_format",
        ),
        CheckConstraint(
            "(status = 'READY') = (file_hash_sha256 IS NOT NULL)", name="ready_has_hash"
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    status: Mapped[str] = _status("PROCESSING")
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    file_hash_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Upload(Base):
    """One signed-URL issuance (§44). Bound to one user, product and purpose; claimed once."""

    __tablename__ = "uploads"
    __table_args__ = (
        CheckConstraint(_in("purpose", UPLOAD_PURPOSES), name="purpose"),
        CheckConstraint(_in("status", UPLOAD_STATUSES), name="status"),
        CheckConstraint("declared_size_bytes > 0", name="declared_size_positive"),
        CheckConstraint(
            f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
            name="rejection_reason",
        ),
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        CheckConstraint(
            "(purpose IN ('PRODUCT_FILE', 'RIGHTS_EVIDENCE')) = (product_id IS NOT NULL) "
            "AND (purpose IN ('PAYMENT_EVIDENCE', 'ADDITIONAL_EVIDENCE', 'REFUND_EVIDENCE')) "
            "= (order_id IS NOT NULL)",
            name="purpose_target",
        ),
        Index("ix_uploads_user_id_created_at", "user_id", "created_at"),
        Index("ix_uploads_order_id", "order_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    purpose: Mapped[str] = mapped_column(String(24))
    # Product uploads name a product; payment uploads name an order, and a QR code
    # image names neither until a destination uses it (migration 0008, P6).
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id"), index=True
    )
    order_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.orders.id", use_alter=True)
    )
    declared_content_type: Mapped[str] = mapped_column(String(100))
    # D-067: the extension of the client's file name (never the name itself); it must
    # belong to the declared and the detected type. NULL only on uploads made before 0008.
    declared_extension: Mapped[str | None] = mapped_column(String(10))
    declared_size_bytes: Mapped[int] = mapped_column(BigInteger)
    object_key: Mapped[str] = mapped_column(String(128), unique=True)
    uploads_policy_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = _status("ISSUED")
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductFile(Base):
    """A processed file of a version, written only by the media-processor."""

    __tablename__ = "product_files"
    __table_args__ = (
        CheckConstraint(_in("role", FILE_ROLES), name="role"),
        CheckConstraint(_in("status", FILE_STATUSES), name="status"),
        CheckConstraint(_in("scan_status", SCAN_STATUSES), name="scan_status"),
        CheckConstraint(
            f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
            name="rejection_reason",
        ),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("role = 'PREVIEW' OR upload_id IS NOT NULL", name="original_has_upload"),
        # Clean means scanned clean and not rejected; nothing else is ever CLEAN.
        CheckConstraint(
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
            name="clean_is_scanned",
        ),
        Index("ix_product_files_sha256", "sha256"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_versions.id"), index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    upload_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id")
    )
    bucket: Mapped[str] = mapped_column(String(63))
    object_key: Mapped[str] = mapped_column(String(256))
    mime_type_detected: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    scan_status: Mapped[str] = mapped_column(String(16))
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    # Internal only (scanner and signature names); the consumer API cannot read it.
    scan_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


# One ORIGINAL file per upload.
Index(
    "uq_product_files_upload_id_original",
    ProductFile.upload_id,
    unique=True,
    postgresql_where=text("role = 'ORIGINAL'"),
)


class ProductFingerprint(Base):
    __tablename__ = "product_fingerprints"
    __table_args__ = (
        CheckConstraint(_in("kind", FINGERPRINT_KINDS), name="kind"),
        CheckConstraint(
            "(kind IN ('PHASH', 'VIDEO_FRAME_PHASH')) = (value_int IS NOT NULL)",
            name="phash_has_int",
        ),
        CheckConstraint(
            "(kind = 'VIDEO_FRAME_PHASH') = (frame_index IS NOT NULL)", name="frame_index"
        ),
        UniqueConstraint(
            "product_file_id", "kind", "frame_index", postgresql_nulls_not_distinct=True
        ),
        Index("ix_product_fingerprints_kind_value", "kind", "value"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_files.id")
    )
    kind: Mapped[str] = mapped_column(String(24))
    # Hex digest or hash; the pHash as 16 hex digits (and as a signed 64-bit integer).
    value: Mapped[str] = mapped_column(String(64))
    value_int: Mapped[int | None] = mapped_column(BigInteger)
    frame_index: Mapped[int | None] = mapped_column(SmallInteger)
    # Internal only: the compressed Chromaprint fingerprint for later comparison (P8).
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class FingerprintBand(Base):
    """8 bands of 8 bits per pHash: candidates within Hamming distance 7 share a band."""

    __tablename__ = "fingerprint_bands"
    __table_args__ = (
        CheckConstraint("band_no BETWEEN 0 AND 7", name="band_no"),
        CheckConstraint("band_value BETWEEN 0 AND 255", name="band_value"),
        Index("ix_fingerprint_bands_band_no_band_value", "band_no", "band_value"),
        {"schema": "core"},
    )

    fingerprint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_fingerprints.id"), primary_key=True
    )
    band_no: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    band_value: Mapped[int] = mapped_column(SmallInteger)


class ContentMatchSignal(Base):
    """A risk signal, never a verdict (§5, §6). Append-only; never shown to consumers."""

    __tablename__ = "content_match_signals"
    __table_args__ = (
        CheckConstraint(_in("kind", MATCH_KINDS), name="kind"),
        CheckConstraint("distance >= 0", name="distance_non_negative"),
        CheckConstraint("product_file_id <> matched_product_file_id", name="not_self"),
        UniqueConstraint(
            "product_file_id",
            "matched_product_file_id",
            "kind",
            name="uq_content_match_signals_file_match_kind",
        ),
        Index("ix_content_match_signals_matched_product_file_id", "matched_product_file_id"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_files.id")
    )
    matched_product_file_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.product_files.id")
    )
    kind: Mapped[str] = mapped_column(String(24))
    distance: Mapped[int] = mapped_column(SmallInteger)
    same_creator: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = _now()


class RightsProvenance(Base):
    __tablename__ = "rights_provenance"
    __table_args__ = (
        CheckConstraint(_in("origin_type", ORIGIN_TYPES), name="origin_type"),
        CheckConstraint(
            _in("verification_status", VERIFICATION_STATUSES), name="verification_status"
        ),
        CheckConstraint(_in("evidence_status", EVIDENCE_STATUSES), name="evidence_status"),
        # §6: UNKNOWN must never become a publishable or sellable state.
        CheckConstraint(
            "NOT (origin_type = 'UNKNOWN' AND verification_status = 'ACCEPTED')",
            name="unknown_never_accepted",
        ),
        CheckConstraint(
            "parent_product_id IS NULL OR parent_product_id <> product_id", name="not_own_parent"
        ),
        CheckConstraint(
            "original_file_hash IS NULL OR original_file_hash ~ '^[0-9a-f]{64}$'",
            name="original_file_hash_format",
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id"), unique=True
    )
    creator_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    current_rights_holder_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    origin_type: Mapped[str] = _status("UNKNOWN")
    current_declaration_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.rights_declarations.id", use_alter=True)
    )
    verification_status: Mapped[str] = _status("PENDING")
    evidence_status: Mapped[str] = _status("NONE")
    original_file_hash: Mapped[str | None] = mapped_column(String(64))
    # The seller's claims: evidence only, never the platform's accepted rights (§6).
    claimed_resale_allowed: Mapped[bool | None] = mapped_column(Boolean)
    claimed_transfer_allowed: Mapped[bool | None] = mapped_column(Boolean)
    external_rights_holder: Mapped[str | None] = mapped_column(String(EXTERNAL_TEXT_MAX))
    external_licence_id: Mapped[str | None] = mapped_column(String(EXTERNAL_TEXT_MAX))
    external_licence_name: Mapped[str | None] = mapped_column(String(EXTERNAL_TEXT_MAX))
    external_licence_expires_at: Mapped[date | None] = mapped_column(Date)
    # Authoritative values: NULL until staff accept the rights (P10).
    resale_allowed: Mapped[bool | None] = mapped_column(Boolean)
    transfer_allowed: Mapped[bool | None] = mapped_column(Boolean)
    derivative_creation_allowed: Mapped[bool | None] = mapped_column(Boolean)
    derivative_resale_allowed: Mapped[bool | None] = mapped_column(Boolean)
    licence_type_code: Mapped[str | None] = mapped_column(String(32))
    # A platform licence (P6 adds the foreign key with core.licenses).
    source_license_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    parent_product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id"), index=True
    )
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class RightsDeclaration(Base):
    """A server-recorded declaration (§6) with its policy version. Append-only."""

    __tablename__ = "rights_declarations"
    __table_args__ = (
        CheckConstraint(_in("origin_type", DECLARABLE_ORIGINS), name="origin_type"),
        CheckConstraint("policy_version >= 1", name="policy_version_positive"),
        CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name="text_sha256_format"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    provenance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.rights_provenance.id"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("core.users.id"))
    origin_type: Mapped[str] = mapped_column(String(32))
    policy_version: Mapped[int] = mapped_column(Integer)
    text_sha256: Mapped[str] = mapped_column(String(64))
    claims: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = _now()


class RightsEvidence(Base):
    """Evidence only, never authoritative (§6). New versions supersede; nothing is deleted."""

    __tablename__ = "rights_evidence"
    __table_args__ = (
        CheckConstraint(_in("evidence_type", EVIDENCE_TYPES), name="evidence_type"),
        CheckConstraint(_in("status", FILE_STATUSES), name="status"),
        CheckConstraint(_in("scan_status", SCAN_STATUSES), name="scan_status"),
        CheckConstraint(_in("review_status", REVIEW_STATUSES), name="review_status"),
        CheckConstraint(
            f"rejection_reason IS NULL OR {_in('rejection_reason', REJECTION_REASONS)}",
            name="rejection_reason",
        ),
        CheckConstraint("version_no >= 1", name="version_no_positive"),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint(
            "status <> 'CLEAN' OR (scan_status = 'CLEAN' AND rejection_reason IS NULL "
            "AND sha256 IS NOT NULL)",
            name="clean_is_scanned",
        ),
        UniqueConstraint("provenance_id", "version_no"),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    public_id: Mapped[str] = mapped_column(String(16), unique=True)
    provenance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.rights_provenance.id")
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id"), index=True
    )
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.users.id")
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.uploads.id"), unique=True
    )
    evidence_type: Mapped[str] = mapped_column(String(24))
    version_no: Mapped[int] = mapped_column(Integer)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.rights_evidence.id"), unique=True
    )
    bucket: Mapped[str | None] = mapped_column(String(63))
    object_key: Mapped[str | None] = mapped_column(String(256))
    mime_type_detected: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = _status("PENDING", 16)
    scan_status: Mapped[str] = _status("PENDING", 16)
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    scan_detail: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = _status("PENDING", 16)
    reviewed_by_admin_id: Mapped[str | None] = mapped_column(String(32))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModerationCase(Base):
    __tablename__ = "moderation_cases"
    __table_args__ = (
        CheckConstraint(_in("subject_type", MODERATION_SUBJECTS), name="subject_type"),
        CheckConstraint(_in("reason", MODERATION_REASONS), name="reason"),
        CheckConstraint(_in("status", MODERATION_CASE_STATUSES), name="status"),
        CheckConstraint(
            f"decision IS NULL OR {_in('decision', MODERATION_DECISIONS)}", name="decision"
        ),
        CheckConstraint(
            "subject_type <> 'PRODUCT' OR product_id IS NOT NULL", name="product_subject"
        ),
        {"schema": "core"},
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    # "CASE-" + 12 characters: a four-letter prefix needs 17.
    public_id: Mapped[str] = mapped_column(String(20), unique=True)
    subject_type: Mapped[str] = mapped_column(String(16))
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("core.products.id")
    )
    listing_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = _status("OPEN", 16)
    # Internal: counts of match signals at submission. Never returned to consumers.
    risk_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    assigned_admin_id: Mapped[str | None] = mapped_column(String(32))
    decision: Mapped[str | None] = mapped_column(String(16))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()


# At most one open (not closed) case per product.
Index(
    "uq_moderation_cases_product_id_open",
    ModerationCase.product_id,
    unique=True,
    postgresql_where=text("status <> 'CLOSED'"),
)
