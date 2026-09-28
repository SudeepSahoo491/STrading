"""Request models for products, uploads and rights (P4; API_CONTRACT §3).

Every model rejects unknown fields, so a client can never send a status, a price, an owner,
a verified flag or an accepted right (mass assignment, §50). Text is length-limited and may
not contain control characters.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from strading.core.envelope import StrictModel
from strading.db.models.products import (
    DESCRIPTION_MAX,
    EXTERNAL_TEXT_MAX,
    TAG_MAX,
    TAGS_MAX,
    TITLE_MAX,
)
from strading.products.policies import ProductType

# Printable text: no ASCII or C1 control characters (newlines are allowed in descriptions).
_NO_CONTROL = r"^[^\x00-\x1f\x7f-\x9f]*$"
_NO_CONTROL_MULTILINE = r"^[^\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]*$"
PUBLIC_ID = r"^[A-Za-z]{3,4}-[0-9A-Za-z]{12}$"
CONTENT_TYPE = r"^[a-z]+/[a-z0-9][a-z0-9.+-]{0,80}$"

Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=TITLE_MAX, pattern=_NO_CONTROL
    ),
]
Tag = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=1, max_length=TAG_MAX, pattern=_NO_CONTROL
    ),
]
ExternalText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=EXTERNAL_TEXT_MAX, pattern=_NO_CONTROL
    ),
]
PublicId = Annotated[str, StringConstraints(pattern=PUBLIC_ID)]


class ProductCreateIn(StrictModel):
    title: Title
    description: str = Field(default="", max_length=DESCRIPTION_MAX, pattern=_NO_CONTROL_MULTILINE)
    product_type: ProductType
    # D-048 item 5: in V1 the category must equal the product type; it may be omitted.
    category: ProductType | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=TAGS_MAX)

    @field_validator("tags")
    @classmethod
    def _unique_tags(cls, tags: list[str]) -> list[str]:
        return list(dict.fromkeys(tags))

    @model_validator(mode="after")
    def _category_matches(self) -> ProductCreateIn:
        if self.category is not None and self.category != self.product_type:
            raise ValueError("category must equal product_type in this version")
        return self


class UploadIn(StrictModel):
    purpose: Literal["PRODUCT_FILE", "RIGHTS_EVIDENCE"]
    product_id: PublicId
    content_type: str = Field(pattern=CONTENT_TYPE)
    # D-067: the client's file name; only its extension is kept, and it must match.
    file_name: str = Field(min_length=3, max_length=255)
    size_bytes: int = Field(ge=1, le=1 << 40)


class VersionIn(StrictModel):
    upload_id: PublicId


class LicensedResaleIn(StrictModel):
    """The seller's claims about an external licence: evidence metadata only (D-048 item 4)."""

    external_rights_holder: ExternalText | None = None
    external_licence_id: ExternalText | None = None
    external_licence_name: ExternalText | None = None
    claimed_resale_allowed: bool | None = None
    claimed_transfer_allowed: bool | None = None
    external_licence_expires_at: date | None = None


class DeclarationIn(StrictModel):
    origin_type: Literal["ORIGINAL_CREATION", "LICENSED_RESALE"]
    declaration_version: int = Field(ge=1)
    licensed_resale: LicensedResaleIn | None = None


class EvidenceIn(StrictModel):
    upload_id: PublicId
    evidence_type: Literal[
        "LICENCE_DOCUMENT",
        "PURCHASE_RECEIPT",
        "SOURCE_FILE",
        "PROJECT_FILE",
        "CREATION_METADATA",
        "EARLIER_VERSION",
        "OTHER",
    ]
    supersedes_evidence_id: PublicId | None = None
