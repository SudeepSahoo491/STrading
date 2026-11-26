"""Versioned P5 policies, read from runtime configuration (§8, §89; D-032, D-049, D-051).

All three are seeded by migration 0007 with owner-approved values, and all fail closed: a
missing or malformed policy makes the dependent operation unavailable, it never falls back
to a value in code.

* ``listing.price_rules``: the hard listing limits, ₹101 minimum and ₹10,000 maximum
  (D-049 item 12), with room for per-category maximums (none are set).
* ``discovery.price_bands``: exactly the three PDF §8 bands (D-049 items 3 and 11). They are
  discovery filters only and never limit a listing price.
* ``licence.types``: the V1 platform licence types, ``PERSONAL_NO_RESALE`` and
  ``PERSONAL_RESALE`` only (D-051). A code is an identifier; its permissions are policy data,
  copied into each licence at issuance (P6), so a policy change never rewrites a licence.
"""

from __future__ import annotations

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
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.errors import AppError, ErrorCode
from strading.products.policies import LICENCE_TYPES_KEY, ProductType
from strading.runtime_config import get_current_policy

logger = logging.getLogger(__name__)

PRICE_RULES_KEY: Final = "listing.price_rules"
PRICE_BANDS_KEY: Final = "discovery.price_bands"
STEP_UP_KEY: Final = "listing.step_up"
LIFETIME_KEY: Final = "listing.lifetime"
BUYER_CANCELLATIONS_KEY: Final = "listing.buyer_cancellations"
SELLER_CANCELLATIONS_KEY: Final = "listing.seller_cancellations"
__all__ = ["LICENCE_TYPES_KEY", "PRICE_BANDS_KEY", "PRICE_RULES_KEY"]

# 1 crore rupees: a sanity ceiling for policy values, far above any V1 limit.
_POLICY_CEILING_PAISE: Final = 1_000_000_000
Paise = Annotated[int, Field(strict=True, ge=1, le=_POLICY_CEILING_PAISE)]
LicenceCode = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]{2,31}$")]
PermittedAction = Literal["VIEW_IN_APP", "PERSONAL_USE"]


class PriceRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    min_price_paise: Paise
    max_price_paise: Paise
    category_max_price_paise: dict[ProductType, Paise] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> PriceRules:
        if self.max_price_paise < self.min_price_paise:
            raise ValueError("The maximum price is below the minimum.")
        if any(v < self.min_price_paise for v in self.category_max_price_paise.values()):
            raise ValueError("A category maximum is below the minimum price.")
        return self

    def max_for(self, product_type: str) -> int:
        """The configured maximum: the global one, lowered by a category maximum if set."""
        category = self.category_max_price_paise.get(product_type)  # type: ignore[call-overload]
        return self.max_price_paise if category is None else min(self.max_price_paise, category)


class ListingStepUp(BaseModel):
    """PDF §48: a large-value listing needs step-up authentication. The threshold is the
    owner's value (D-064 item 6: ₹5,000 or more), from versioned policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    threshold_paise: Paise

    def required_for(self, price_paise: int) -> bool:
        return price_paise >= self.threshold_paise


class ListingLifetime(BaseModel):
    """D-122 item 2: how long a listing stays for sale before it ends unsold (owner: 48 hours;
    1 hour since D-155, counted again from each released hold)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    for_sale_hours: int = Field(strict=True, ge=1, le=24 * 365)


class ListingSellerCancellations(BaseModel):
    """D-156: the seller's own cancellations in a row (no sale in between) that open a review
    case for the Super Admin (owner: 10). Automatic ends never count."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    review_after: int = Field(strict=True, ge=2, le=1000)


class ListingBuyerCancellations(BaseModel):
    """D-155: a listing ends at this many buyer cancellations (owner: 3); a 29-minute expiry is
    not a cancellation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ends_after: int = Field(strict=True, ge=1, le=100)


class PriceBand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    min_paise: Paise
    max_paise: Paise

    @model_validator(mode="after")
    def _ordered(self) -> PriceBand:
        if self.max_paise < self.min_paise:
            raise ValueError("A band's maximum is below its minimum.")
        if self.min_paise % 100 or self.max_paise % 100:
            raise ValueError("Band edges are whole rupees.")
        return self

    @property
    def band_id(self) -> str:
        """A stable identifier from the edges in rupees, e.g. ``"500_1999"``."""
        return f"{self.min_paise // 100}_{self.max_paise // 100}"


class PriceBands(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    bands: list[PriceBand] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _unique(self) -> PriceBands:
        ids = [band.band_id for band in self.bands]
        if len(ids) != len(set(ids)):
            raise ValueError("Band identifiers must be unique.")
        return self

    def find(self, band_id: str) -> PriceBand | None:
        return next((band for band in self.bands if band.band_id == band_id), None)


class LicenceType(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    display_name: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    permitted_actions: list[PermittedAction] = Field(min_length=1)
    resale_allowed: bool
    transfer_allowed: bool
    derivative_creation_allowed: bool
    derivative_resale_allowed: bool
    term: Literal["PERPETUAL_UNTIL_REVOKED"]
    offerable: bool

    @model_validator(mode="after")
    def _consistent(self) -> LicenceType:
        if self.resale_allowed and not self.transfer_allowed:
            raise ValueError("Resale moves the licence to the buyer, so it needs transfer.")
        return self


class LicenceTypes(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    codes: dict[LicenceCode, LicenceType] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class Versioned[T]:
    version: int
    value: T


def _parse[T: BaseModel](model: type[T], params: Mapping[str, Any] | None) -> T | None:
    if params is None:
        return None
    try:
        return model.model_validate(dict(params))
    except ValidationError:
        return None


def parse_price_rules(params: Mapping[str, Any] | None) -> PriceRules | None:
    return _parse(PriceRules, params)


def parse_price_bands(params: Mapping[str, Any] | None) -> PriceBands | None:
    return _parse(PriceBands, params)


def parse_licence_types(params: Mapping[str, Any] | None) -> LicenceTypes | None:
    return _parse(LicenceTypes, params)


async def _required[T: BaseModel](session: AsyncSession, key: str, model: type[T]) -> Versioned[T]:
    current = await get_current_policy(session, key)
    parsed = None if current is None else _parse(model, current[1])
    if current is None or parsed is None:
        # Fail closed: never fall back to values held in code.
        logger.error("listing_policy_unavailable", extra={"policy_key": key})
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return Versioned(current[0], parsed)


async def price_rules(session: AsyncSession) -> Versioned[PriceRules]:
    return await _required(session, PRICE_RULES_KEY, PriceRules)


async def price_bands(session: AsyncSession) -> Versioned[PriceBands]:
    return await _required(session, PRICE_BANDS_KEY, PriceBands)


async def licence_types(session: AsyncSession) -> Versioned[LicenceTypes]:
    return await _required(session, LICENCE_TYPES_KEY, LicenceTypes)


async def step_up_rules(session: AsyncSession) -> Versioned[ListingStepUp]:
    return await _required(session, STEP_UP_KEY, ListingStepUp)
