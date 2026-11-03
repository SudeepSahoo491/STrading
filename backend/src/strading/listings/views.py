"""Response models for listings, discovery and the listing-limit preview (API_CONTRACT §4, §5).

* No response carries the seller's username or display name (§42 owner note), internal
  capacity figures, the capacity model or anything worded as a balance (§12, §79). The only
  capacity-derived value is the listing limit, "You can currently list this product up to
  ₹X", returned while a listing is being created (§12, §13 step 7).
* Money is always ``{amount_paise, display}`` (§55).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from pydantic import Field

from strading.core.envelope import MoneyOut, StrictModel

# PDF §26, verbatim: mandatory on the product detail page.
REWARD_DISCLAIMER: Final = (
    "Purchase reward is a promotional platform credit. It is not an investment and does not "
    "guarantee financial return."
)


class RewardOut(StrictModel):
    amount_paise: int
    display: str
    label: str  # e.g. "₹129.00 (6.2% + ₹5)"


class LicenceOut(StrictModel):
    code: str
    name: str | None = None
    resale_allowed: bool
    transferable: bool


class ControlOut(StrictModel):
    control_code: str
    result: str


class ListingOut(StrictModel):
    """The seller's own view."""

    listing_id: str
    listing_type: Literal["ORIGINAL", "RESALE"]
    status: str
    product_id: str
    version_id: str
    source_license_id: str | None
    licence: LicenceOut
    title: str
    description: str
    display_title: str | None
    display_description: str | None
    price: MoneyOut
    max_allowed_at_publish: MoneyOut | None
    controls: list[ControlOut]
    available_to_buyers: bool
    created_at: datetime
    published_at: datetime | None
    sold_at: datetime | None
    cancelled_at: datetime | None


class ListingSummaryOut(StrictModel):
    listing_id: str
    listing_type: Literal["ORIGINAL", "RESALE"]
    status: str
    product_id: str
    title: str
    price: MoneyOut
    created_at: datetime


class ListingListOut(StrictModel):
    items: list[ListingSummaryOut]
    next_cursor: str | None


class FileInfoOut(StrictModel):
    content_type: str | None
    size_bytes: int | None


class PublicListingOut(StrictModel):
    """The public detail of an available listing (§26). No seller identity (§42)."""

    listing_id: str
    listing_type: Literal["ORIGINAL", "RESALE"]
    product_id: str
    product_type: str
    title: str
    description: str
    price: MoneyOut
    purchase_reward: RewardOut
    reward_disclaimer: str = REWARD_DISCLAIMER
    licence: LicenceOut
    preview_url: str | None
    file_info: FileInfoOut
    version_no: int
    published_at: datetime | None
    # P6: the payment routes a buyer can choose (§0A); never the destination details (§14).
    payment_routes: list[Literal["BANK", "UPI", "QR"]] = Field(default_factory=list)


class ListingCardOut(StrictModel):
    listing_id: str
    product_id: str
    product_type: str
    title: str
    price: MoneyOut
    purchase_reward: RewardOut
    licence: LicenceOut
    preview_url: str | None


class PriceBandOut(StrictModel):
    band_id: str
    min: MoneyOut
    max: MoneyOut


class DiscoveryOut(StrictModel):
    items: list[ListingCardOut]
    next_cursor: str | None
    price_bands: list[PriceBandOut]
    price_band: str | None
    sort: str
    # The title search the server applied (owner D-124), normalized; None without one.
    query: str | None = None


class ListingLimitOut(StrictModel):
    """The listing limit while a price is typed (§13 step 7). Never a balance (§79)."""

    max_allowed: MoneyOut
    min_allowed: MoneyOut
    within_limit: bool | None
    explanation: str
