"""Response models for Owned Things (PDF §30; owner decisions D-071, D-099).

An Owned Thing is addressed by its licence ID (``LIC-…``): each owned item carries exactly
one licence. The ``viewer`` block states the owner's rules the app must apply. Since D-099 the
purchased file is delivered once to the buyer's app, verified against the recorded SHA-256
and kept in its encrypted, Keystore-backed store, where it opens offline inside STrading only.
The server enforces what it can (session-bound, short-lived delivery; API-served bytes; no
storage URLs; one confirmed delivery per item), and the app enforces the rest
(``FLAG_SECURE``, no share, export, save or open-with path). Certificates stay online-only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from strading.core.envelope import StrictModel

AccessStatus = Literal["ACTIVE", "REVOKED", "SUSPENDED", "TRANSFERRED"]
LicenceStatus = Literal["ACTIVE", "TRANSFERRED", "REVOKED", "SUSPENDED", "EXPIRED"]
# D-099: PENDING until the buyer's app has confirmed every original file; then DELIVERED.
DeliveryStatus = Literal["PENDING", "DELIVERED"]


class ViewerPolicyOut(StrictModel):
    """Owner D-071 as amended by D-099. Fixed values: nothing here is negotiable by the client.

    ``offline_viewing_allowed``: a delivered item opens from the app's encrypted store without
    a server call. ``online_authorization_required`` is false for that opening; the delivery
    itself and every certificate still need the server."""

    online_authorization_required: Literal[False] = False
    offline_viewing_allowed: Literal[True] = True
    screenshots_allowed: Literal[False] = False
    screen_recording_allowed: Literal[False] = False
    download_allowed: Literal[False] = False
    share_allowed: Literal[False] = False
    export_allowed: Literal[False] = False
    open_with_allowed: Literal[False] = False


class OwnedItemOut(StrictModel):
    license_id: str
    product_id: str
    title: str
    product_type: str
    content_version_id: str
    access_status: AccessStatus
    licence_status: LicenceStatus
    acquired_at: datetime
    can_open: bool
    delivery_status: DeliveryStatus


class OwnedItemListOut(StrictModel):
    items: list[OwnedItemOut]
    next_cursor: str | None
    viewer: ViewerPolicyOut = ViewerPolicyOut()


class ContentFileOut(StrictModel):
    index: int
    mime_type: str
    size_bytes: int | None
    # The trusted hash recorded when the file was checked; the app verifies the received
    # bytes against it before it confirms the delivery (D-099).
    sha256: str
    content_url: str


class ContentSessionOut(StrictModel):
    session_id: str
    license_id: str
    expires_at: datetime
    files: list[ContentFileOut]
    viewer: ViewerPolicyOut = ViewerPolicyOut()


class SyncAccessOut(StrictModel):
    license_id: str
    access_status: AccessStatus
    licence_status: LicenceStatus
    purge_required: bool
    checked_at: datetime


class DeliveredFileIn(StrictModel):
    index: int = Field(ge=1, le=1000)
    sha256: str = Field(pattern="^[0-9a-f]{64}$")


class DeliveryReceiptIn(StrictModel):
    """The app's confirmation after it received, verified and committed every file."""

    session_id: str = Field(max_length=40)
    files: list[DeliveredFileIn] = Field(min_length=1, max_length=1000)
