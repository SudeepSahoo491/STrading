"""Response models for licences and certificate access (PDF §6; owner decision D-072)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import StrictModel

LicenceStatus = Literal["ACTIVE", "TRANSFERRED", "REVOKED", "SUSPENDED", "EXPIRED"]


class LicenceOut(StrictModel):
    license_id: str
    product_id: str
    product_title: str
    product_version_id: str
    product_version_no: int
    licence_type_code: str
    status: LicenceStatus
    licence_version: int
    permitted_actions: list[str]
    resale_allowed: bool
    transfer_allowed: bool
    # The server's answer for "Sell this item" now: the same rule that guards a new listing.
    resale_eligible: bool
    # The listing already open on this licence, if any.
    active_listing_id: str | None
    product_file_hash: str | None
    platform_terms_version: str | None
    licence_hash: str | None
    issued_at: datetime


class LicenceListOut(StrictModel):
    items: list[LicenceOut]
    next_cursor: str | None


class CertificateGrantOut(StrictModel):
    """A short-lived, single-purpose authorization (D-072). The URL is an API path that also
    needs the caller's bearer token and backend session; it is never a storage URL."""

    certificate_url: str
    expires_at: datetime
