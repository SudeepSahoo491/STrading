"""Response models for Owned Things (PDF §30; owner decision D-071).

An Owned Thing is addressed by its licence ID (``LIC-…``): each owned item carries exactly
one licence. The ``viewer`` block states the owner's rules the app must apply; the server
enforces what it can (short-lived, session-bound authorization; API-served bytes; no storage
URLs), and the app enforces the rest (``FLAG_SECURE``, encrypted Keystore-backed cache, no
share, export, save or open-with path, and **no offline opening in V1**).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import StrictModel

AccessStatus = Literal["ACTIVE", "REVOKED", "SUSPENDED", "TRANSFERRED"]
LicenceStatus = Literal["ACTIVE", "TRANSFERRED", "REVOKED", "SUSPENDED", "EXPIRED"]


class ViewerPolicyOut(StrictModel):
    """Owner D-071. Fixed values: nothing here is negotiable by the client."""

    online_authorization_required: Literal[True] = True
    offline_viewing_allowed: Literal[False] = False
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


class OwnedItemListOut(StrictModel):
    items: list[OwnedItemOut]
    next_cursor: str | None
    viewer: ViewerPolicyOut = ViewerPolicyOut()


class ContentFileOut(StrictModel):
    index: int
    mime_type: str
    size_bytes: int | None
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
