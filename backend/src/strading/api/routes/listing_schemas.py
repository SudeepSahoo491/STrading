"""Request models for listings (P5; API_CONTRACT §5).

Every model rejects unknown fields, so a client can never send a status, a maximum price, a
capacity, a reward, a ``verified``/``approved``/``resale_allowed`` flag, a role or a
moderation result (mass assignment, §50). Prices are strict integers in paise: booleans,
floats and strings are refused.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from strading.api.routes.product_schemas import PUBLIC_ID
from strading.core.envelope import StrictModel
from strading.db.models.listings import DISPLAY_DESCRIPTION_MAX, DISPLAY_TITLE_MAX

_NO_CONTROL = r"^[^\x00-\x1f\x7f-\x9f]*$"
_NO_CONTROL_MULTILINE = r"^[^\x00-\x09\x0b\x0c\x0e-\x1f\x7f-\x9f]*$"

ListingType = Literal["ORIGINAL", "RESALE"]
PublicId = Annotated[str, StringConstraints(pattern=PUBLIC_ID)]
# Far above the ₹10,000 policy maximum; the policy decides, this only bounds the input.
PricePaise = Annotated[int, Field(strict=True, ge=1, le=100_000_000_000)]
LicenceCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{2,31}$")]
DisplayTitle = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=DISPLAY_TITLE_MAX, pattern=_NO_CONTROL
    ),
]
DisplayDescription = Annotated[
    str,
    StringConstraints(max_length=DISPLAY_DESCRIPTION_MAX, pattern=_NO_CONTROL_MULTILINE),
]


def _check_subject(
    listing_type: str, product_id: str | None, source_license_id: str | None
) -> None:
    if listing_type == "ORIGINAL" and (product_id is None or source_license_id is not None):
        raise ValueError("An ORIGINAL listing names its product_id and no source_license_id.")
    if listing_type == "RESALE" and (source_license_id is None or product_id is not None):
        raise ValueError("A RESALE listing names its source_license_id and no product_id.")


class ListingCreateIn(StrictModel):
    listing_type: ListingType
    product_id: PublicId | None = None
    source_license_id: PublicId | None = None
    licence_type_code: LicenceCode | None = None
    price_paise: PricePaise
    display_title: DisplayTitle | None = None
    display_description: DisplayDescription | None = None

    @model_validator(mode="after")
    def _subject(self) -> ListingCreateIn:
        _check_subject(self.listing_type, self.product_id, self.source_license_id)
        if self.listing_type == "ORIGINAL" and self.licence_type_code is None:
            raise ValueError("An ORIGINAL listing offers a licence_type_code.")
        if self.listing_type == "RESALE" and self.licence_type_code is not None:
            raise ValueError("A RESALE listing keeps the licence type of the licence it resells.")
        return self


class ListingLimitIn(StrictModel):
    """``POST /v1/listings/resale-preview``: the listing limit while the price is typed."""

    listing_type: ListingType
    product_id: PublicId | None = None
    source_license_id: PublicId | None = None
    price_paise: PricePaise | None = None

    @model_validator(mode="after")
    def _subject(self) -> ListingLimitIn:
        _check_subject(self.listing_type, self.product_id, self.source_license_id)
        return self


class ListingUpdateIn(StrictModel):
    """Display metadata, and the price while the listing is still a draft. Never the product,
    version, file, licence or source licence (D-049 item 6)."""

    display_title: DisplayTitle | None = None
    display_description: DisplayDescription | None = None
    price_paise: PricePaise | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> ListingUpdateIn:
        if not self.model_fields_set:
            raise ValueError("Nothing to change.")
        if "price_paise" in self.model_fields_set and self.price_paise is None:
            raise ValueError("The price cannot be removed.")
        return self
