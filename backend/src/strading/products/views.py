"""Response models for the product, upload and rights endpoints (API_CONTRACT §3).

Never included: bucket names, object keys or unsigned object URLs (only short-lived signed
URLs), scanner details, fingerprint values other than SHA-256, match signals, and other
users' identities (D-047 items 3, 13 and 15; Q-041).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from strading.core.envelope import StrictModel


class VersionOut(StrictModel):
    version_id: str
    version_no: int
    status: str
    rejection_reason: str | None = None
    preview_url: str | None = None
    created_at: datetime
    processed_at: datetime | None = None


class ProductOut(StrictModel):
    """The owner's view of their product (D-047 item 1)."""

    product_id: str
    title: str
    description: str
    category: str
    product_type: str
    tags: list[str]
    status: str
    moderation_status: str
    current_version: VersionOut | None = None
    versions: list[VersionOut]
    created_at: datetime
    updated_at: datetime
    # D-156: the seller may delete it now (no open listing); the server decides.
    can_delete: bool = False


class ProductSummaryOut(StrictModel):
    product_id: str
    title: str
    product_type: str
    status: str
    moderation_status: str
    current_version_status: str | None = None
    created_at: datetime
    can_delete: bool = False  # D-156


class ProductListOut(StrictModel):
    items: list[ProductSummaryOut]
    next_cursor: str | None = None


class UploadOut(StrictModel):
    upload_id: str
    method: Literal["PUT"]
    signed_put_url: str
    required_headers: dict[str, str]
    expires_at: datetime


class DeclarationTextsOut(StrictModel):
    ORIGINAL_CREATION: str
    LICENSED_RESALE: str


class DeclarationPolicyOut(StrictModel):
    version: int
    texts: DeclarationTextsOut


class DeclarationOut(StrictModel):
    origin_type: str
    policy_version: int
    recorded_at: datetime


class ClaimsOut(StrictModel):
    """What the seller claims about an external licence: evidence only (§6)."""

    external_rights_holder: str | None = None
    external_licence_id: str | None = None
    external_licence_name: str | None = None
    claimed_resale_allowed: bool | None = None
    claimed_transfer_allowed: bool | None = None
    external_licence_expires_at: date | None = None


class AcceptedRightsOut(StrictModel):
    """The platform's accepted rights: null until staff accept them (P10)."""

    resale_allowed: bool | None = None
    transfer_allowed: bool | None = None
    derivative_creation_allowed: bool | None = None
    derivative_resale_allowed: bool | None = None
    licence_type_code: str | None = None


class EvidenceOut(StrictModel):
    evidence_id: str
    evidence_type: str
    version_no: int
    status: str
    rejection_reason: str | None = None
    review_status: str
    supersedes_evidence_id: str | None = None
    created_at: datetime


class RightsOut(StrictModel):
    product_id: str
    origin_type: str
    verification_status: str
    evidence_status: str
    declaration: DeclarationOut | None = None
    claims: ClaimsOut
    accepted: AcceptedRightsOut
    evidence: list[EvidenceOut]


class ProvenanceNodeOut(StrictModel):
    product_id: str
    depth: int
    own: bool
    origin_type: str
    verification_status: str
    has_platform_licence_source: bool
    # Only for the caller's own products.
    declarations: list[DeclarationOut] | None = None
    evidence: list[EvidenceOut] | None = None


class ProvenanceOut(StrictModel):
    product_id: str
    chain: list[ProvenanceNodeOut]
    truncated: bool


class FileFingerprintsOut(StrictModel):
    version_id: str
    role: str
    sha256: str | None = None
    kinds: list[str]
    computed_at: datetime


class FingerprintsOut(StrictModel):
    product_id: str
    files: list[FileFingerprintsOut]


class ProductDeletedOut(StrictModel):
    """D-156: the product left My products; its file leaves the server once nothing needs it."""

    product_id: str
    status: str
