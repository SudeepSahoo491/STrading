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

from strading.db.models.products import PRODUCT_TYPES
from strading.media.registry import FORMATS, GENERIC_ARCHIVE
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
Purpose = Literal["PRODUCT_FILE", "RIGHTS_EVIDENCE"]
DeclarableOrigin = Literal["ORIGINAL_CREATION", "LICENSED_RESALE"]
FormatId = Annotated[str, StringConstraints(max_length=100)]
Limit = Annotated[int, Field(ge=1)]
# Must equal the database vocabulary (a unit test checks it).
PRODUCT_TYPE_VALUES: Final = PRODUCT_TYPES


class ArchiveRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allowed_for: list[ProductType] = Field(default_factory=list)
    max_depth: int = Field(ge=1, le=8)
    max_entries: int = Field(ge=1, le=100_000)
    max_total_uncompressed_bytes: Limit
    max_compression_ratio: int = Field(ge=1, le=10_000)
    allowed_inner_formats: list[FormatId] = Field(default_factory=list)


class UploadRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    product_files: dict[ProductType, dict[FormatId, Limit]]
    rights_evidence: dict[FormatId, Limit] = Field(default_factory=dict)
    archives: ArchiveRules | None = None

    @model_validator(mode="after")
    def _consistent(self, info: ValidationInfo) -> UploadRules:
        ceiling = int((info.context or {}).get("max_file_bytes", 0))
        if ceiling <= 0:
            raise ValueError("The worker's file-size ceiling is required.")
        groups = [*self.product_files.values(), self.rights_evidence]
        allowed = {fmt for group in groups for fmt in group}
        inner = set(self.archives.allowed_inner_formats) if self.archives else set()
        if not (allowed | inner) <= set(FORMATS):
            raise ValueError("Only formats from the registry may be allowed.")
        if any(limit > ceiling for group in groups for limit in group.values()):
            raise ValueError("A size limit is above the worker's ceiling.")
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
        if purpose == "RIGHTS_EVIDENCE":
            return self.rights_evidence
        if purpose == "PRODUCT_FILE":
            for key, formats in self.product_files.items():
                if key == product_type:
                    return formats
        return {}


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
