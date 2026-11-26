"""Versioned policies used by P4, read from runtime configuration (D-032, D-048).

* ``uploads.rules`` (D-048 item 3): the allowed formats and size limits per product type, the
  rights-evidence formats, and the archive limits. **Not seeded:** no production defaults are
  invented, so uploads fail closed until the owner publishes a policy. A malformed policy
  also fails closed. An upload records the policy version at issuance, and the worker applies
  that version, so a policy change never alters an upload in flight.
* ``rights.declarations`` (D-048 item 6): the declaration texts. Version 1, with the master
  PDF wording, is seeded by migration 0006. The code reads the active record and never holds
  the texts itself; a missing or malformed policy fails closed.

Example ``uploads.rules`` parameters (values are illustrations, not defaults)::

    {"product_files": {"PHOTO": {"image/jpeg": 52428800, "image/png": 52428800}},
     "rights_evidence": {"application/pdf": 10485760},
     "archives": {"allowed_for": ["TEMPLATE"], "max_depth": 2, "max_entries": 1000,
                  "max_total_uncompressed_bytes": 1073741824, "max_compression_ratio": 100,
                  "allowed_inner_formats": ["image/png", "application/pdf"]}}
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.errors import AppError, ErrorCode
from strading.db.models.products import PRODUCT_TYPES
from strading.media.registry import (
    FORMATS,
    GENERIC_ARCHIVE,
    V1_FORMATS,
    extension_matches,
    file_extension,
)
from strading.runtime_config import get_current_policy, get_policy_version

logger = logging.getLogger(__name__)

UPLOAD_RULES_KEY: Final = "uploads.rules"
DECLARATION_POLICY_KEY: Final = "rights.declarations"
# Reserved for the platform licence-type codes (D-048 item 4, Q-043). Nothing reads it in P4.
LICENCE_TYPES_KEY: Final = "licence.types"

ProductType = Literal[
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
]
Purpose = Literal[
    "PRODUCT_FILE",
    "RIGHTS_EVIDENCE",
    "PAYMENT_EVIDENCE",
    "ADDITIONAL_EVIDENCE",
    "PAYMENT_QR",
    "SUPPORT_ATTACHMENT",
    "REFUND_EVIDENCE",
]
DeclarableOrigin = Literal["ORIGINAL_CREATION", "LICENSED_RESALE"]
FormatId = Annotated[str, StringConstraints(max_length=100)]
Limit = Annotated[int, Field(ge=1)]
# Must equal the database vocabulary (a unit test checks it).
PRODUCT_TYPE_VALUES: Final = PRODUCT_TYPES


PREVIEW_RULES_KEY: Final = "previews.rules"
DRAFTS_KEY: Final = "product.drafts"


class ProductDrafts(BaseModel):
    """D-156: an unfinished draft (never submitted) is deleted after this many hours (owner:
    24), counted from its last change."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expire_hours: int = Field(strict=True, ge=1, le=24 * 365)


ShareBps = Annotated[int, Field(strict=True, ge=1, le=10_000)]


class PreviewRules(BaseModel):
    """Upper bounds for public previews (D-065, Q-044; engineering defaults). A preview is never
    the original file. P4 generates stills only (a downscaled image, one video poster frame),
    which is within every bound; a future page, clip or teaser generator must read these and
    take the smaller of the absolute and the proportional limit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    image_max_long_edge_px: int = Field(strict=True, ge=64, le=2048)
    document_max_pages: int = Field(strict=True, ge=1, le=20)
    document_max_page_share_bps: ShareBps
    video_max_seconds: int = Field(strict=True, ge=1, le=120)
    video_max_duration_share_bps: ShareBps
    audio_max_seconds: int = Field(strict=True, ge=1, le=120)
    audio_max_duration_share_bps: ShareBps
    watermark_required: bool

    def document_pages(self, total_pages: int) -> int:
        """First N pages: the smaller of the absolute and the proportional limit (at least 0)."""
        share = total_pages * self.document_max_page_share_bps // 10_000
        return min(self.document_max_pages, share)

    def clip_seconds(self, duration_seconds: int, *, audio: bool) -> int:
        """Clip length: the smaller of the absolute and the proportional limit, rounded down."""
        limit = self.audio_max_seconds if audio else self.video_max_seconds
        share = self.audio_max_duration_share_bps if audio else self.video_max_duration_share_bps
        return min(limit, duration_seconds * share // 10_000)


class ArchiveRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_for: list[ProductType] = Field(default_factory=list)
    max_depth: int = Field(ge=1, le=8)
    max_entries: int = Field(ge=1, le=100_000)
    max_total_uncompressed_bytes: Limit
    max_compression_ratio: int = Field(ge=1, le=10_000)
    allowed_inner_formats: list[FormatId] = Field(default_factory=list)


CodecName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{2,32}$")]


class CodecRule(BaseModel):
    """The stream codecs a video container may carry (D-065): probed from the file, never
    trusted from the container or the extension. At least one video stream is required; audio
    streams are optional, and every one must use an allowed codec."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    video: list[CodecName] = Field(min_length=1)
    audio: list[CodecName] = Field(default_factory=list)


class UploadRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    product_files: dict[ProductType, dict[FormatId, Limit]]
    rights_evidence: dict[FormatId, Limit] = Field(default_factory=dict)
    # P6 (D-060, D-062): payment screenshots and QR images must be images; stronger evidence
    # (§15, e.g. a transaction video) may be any registry format that is not an archive.
    # Absent groups allow nothing, so payment uploads fail closed until the owner publishes.
    payment_evidence: dict[FormatId, Limit] = Field(default_factory=dict)
    payment_qr: dict[FormatId, Limit] = Field(default_factory=dict)
    additional_evidence: dict[FormatId, Limit] = Field(default_factory=dict)
    # P9 (owner, D-078): support-message and product-report attachments. Any V1 format (SVG
    # only through the strict validator), never an archive. Absent means none are accepted.
    support_attachments: dict[FormatId, Limit] = Field(default_factory=dict)
    archives: ArchiveRules | None = None
    # D-065: every allowed video format needs a codec rule, or the policy is invalid (closed).
    codecs: dict[FormatId, CodecRule] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _v1_allowlist(self) -> UploadRules:
        """D-067 (owner): only the V1 formats and no archives, whatever the registry knows, so
        no later policy version can widen V1 upload support without a code change."""
        groups = [
            *self.product_files.values(),
            self.rights_evidence,
            self.payment_evidence,
            self.payment_qr,
            self.additional_evidence,
            self.support_attachments,
        ]
        if not {fmt for group in groups for fmt in group} <= V1_FORMATS:
            raise ValueError("V1 allows only JPEG, PNG, WebP, SVG, PDF, MP4, MKV and MP3.")
        if self.archives is not None:
            raise ValueError("V1 allows no archives.")
        return self

    @model_validator(mode="after")
    def _consistent(self, info: ValidationInfo) -> UploadRules:
        ceiling = int((info.context or {}).get("max_file_bytes", 0))
        if ceiling <= 0:
            raise ValueError("The worker's file-size ceiling is required.")
        groups = [
            *self.product_files.values(),
            self.rights_evidence,
            self.payment_evidence,
            self.payment_qr,
            self.additional_evidence,
            self.support_attachments,
        ]
        allowed = {fmt for group in groups for fmt in group}
        inner = set(self.archives.allowed_inner_formats) if self.archives else set()
        if not (allowed | inner) <= set(FORMATS):
            raise ValueError("Only formats from the registry may be allowed.")
        if any(limit > ceiling for group in groups for limit in group.values()):
            raise ValueError("A size limit is above the worker's ceiling.")
        images = {*self.payment_evidence, *self.payment_qr}
        if any(FORMATS[fmt].kind != "image" for fmt in images):
            raise ValueError("Payment evidence and QR codes must be images.")
        if any(FORMATS[fmt].zip_container for fmt in self.additional_evidence):
            raise ValueError("Additional payment evidence cannot be an archive.")
        if any(FORMATS[fmt].zip_container for fmt in self.support_attachments):
            raise ValueError("Support attachments cannot be archives.")
        videos = {fmt for fmt in allowed | inner if FORMATS[fmt].kind == "video"}
        if not videos <= set(self.codecs):
            raise ValueError("Every allowed video format needs a codec rule.")
        if not set(self.codecs) <= set(FORMATS):
            raise ValueError("Codec rules may name only registry formats.")
        if any(FORMATS[fmt].zip_container for fmt in allowed) and self.archives is None:
            raise ValueError("Archive limits are required when a ZIP-based format is allowed.")
        for product_type, formats in self.product_files.items():
            if GENERIC_ARCHIVE in formats and (
                self.archives is None or product_type not in self.archives.allowed_for
            ):
                raise ValueError("Generic archives are allowed only for archives.allowed_for.")
        if self.archives and GENERIC_ARCHIVE in inner and self.archives.max_depth < 2:
            raise ValueError("Nested archives need a maximum depth of at least 2.")
        return self

    def allowed(self, purpose: str, product_type: str) -> Mapping[str, int]:
        """The allowed formats and their size limits for one purpose and product type."""
        if purpose == "PRODUCT_FILE":
            for key, formats in self.product_files.items():
                if key == product_type:
                    return formats
            return {}
        groups: dict[str, Mapping[str, int]] = {
            "RIGHTS_EVIDENCE": self.rights_evidence,
            "PAYMENT_EVIDENCE": self.payment_evidence,
            "PAYMENT_QR": self.payment_qr,
            "ADDITIONAL_EVIDENCE": self.additional_evidence,
            # Refund evidence follows the approved payment-evidence limits (D-064, D-078).
            "REFUND_EVIDENCE": self.additional_evidence,
            "SUPPORT_ATTACHMENT": self.support_attachments,
        }
        return groups.get(purpose, {})


def parse_upload_rules(
    params: Mapping[str, Any] | None, *, max_file_bytes: int
) -> UploadRules | None:
    if params is None:
        return None
    try:
        return UploadRules.model_validate(dict(params), context={"max_file_bytes": max_file_bytes})
    except ValidationError as exc:
        # No traceback: validation errors would echo policy values into the log.
        logger.error("upload_rules_invalid", extra={"error_count": exc.error_count()})  # noqa: TRY400
        return None


@dataclass(frozen=True, slots=True)
class VersionedRules:
    version: int
    rules: UploadRules


def check_upload_request(
    allowed: Mapping[str, int], *, content_type: str, file_name: str, size_bytes: int
) -> str:
    """The upload-grant checks (D-067): the declared type is allowed here, the file name's
    extension belongs to that type, and the size is within the limit. Returns the extension to
    record; the media pipeline checks it again against the detected type."""
    if content_type not in allowed:
        raise AppError(ErrorCode.UPLOAD_REJECTED, reason="TYPE_NOT_ALLOWED")
    extension = file_extension(file_name)
    if not extension_matches(content_type, extension) or extension is None:
        raise AppError(ErrorCode.UPLOAD_REJECTED, reason="EXTENSION_MISMATCH")
    if size_bytes > allowed[content_type]:
        raise AppError(ErrorCode.UPLOAD_REJECTED, reason="SIZE_EXCEEDED")
    return extension


async def current_upload_rules(
    session: AsyncSession, *, max_file_bytes: int
) -> VersionedRules | None:
    current = await get_current_policy(session, UPLOAD_RULES_KEY)
    if current is None:
        return None
    rules = parse_upload_rules(current[1], max_file_bytes=max_file_bytes)
    return None if rules is None else VersionedRules(current[0], rules)


async def upload_rules_version(
    session: AsyncSession, version: int, *, max_file_bytes: int
) -> UploadRules | None:
    """The exact policy version an upload was issued under (the worker applies it)."""
    params = await get_policy_version(session, UPLOAD_RULES_KEY, version)
    return parse_upload_rules(params, max_file_bytes=max_file_bytes)


# --------------------------------------------------------------------------- declarations
DeclarationText = Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class DeclarationPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    texts: dict[DeclarableOrigin, DeclarationText]

    @model_validator(mode="after")
    def _complete(self) -> DeclarationPolicy:
        if set(self.texts) != {"ORIGINAL_CREATION", "LICENSED_RESALE"}:
            raise ValueError("Both declaration texts are required.")
        return self


@dataclass(frozen=True, slots=True)
class VersionedDeclarations:
    version: int
    policy: DeclarationPolicy


async def current_declarations(session: AsyncSession) -> VersionedDeclarations | None:
    current = await get_current_policy(session, DECLARATION_POLICY_KEY)
    if current is None:
        return None
    try:
        return VersionedDeclarations(current[0], DeclarationPolicy.model_validate(current[1]))
    except ValidationError as exc:
        logger.error(  # noqa: TRY400
            "declaration_policy_invalid", extra={"error_count": exc.error_count()}
        )
        return None


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
