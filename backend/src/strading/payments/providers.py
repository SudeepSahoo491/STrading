"""Future payment-provider abstractions (PDF §87, §88, §90). **Interfaces only.**

V1 has no payment gateway and no payout provider: buyers pay the seller outside the app and the
backend matches both parties' evidence (D-058, D-060). ``FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER``
is ``FALSE`` and **no implementation of these protocols exists**. Choosing and integrating a
provider needs an owner decision and legal review; nothing here names or assumes one.

``BillingRouter`` is the single place that decides how an order is paid. It returns
``MANUAL_EXTERNAL`` while the flag is off. If the flag were switched on, it fails closed: there
is no provider to route to, so order creation stops rather than silently falling back.
"""

from __future__ import annotations

from typing import Literal, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from strading.runtime_config.service import EXTERNAL_PAYMENT_FLAG, get_flag

BillingRoute = Literal["MANUAL_EXTERNAL"]


class ExternalProviderUnavailableError(RuntimeError):
    """The external-provider flag is on, but no provider is implemented (fail closed)."""


class PaymentProvider(Protocol):
    """A future collection provider (§87). Never implemented in V1."""

    async def create_payment(self, *, order_public_id: str, amount_paise: int) -> str:
        """Start a collection and return the provider's reference."""
        ...

    async def payment_status(self, *, provider_reference: str) -> str:
        """The provider's authoritative status for one collection."""
        ...


class PayoutProvider(Protocol):
    """A future payout provider (§88). Never implemented in V1."""

    async def create_payout(self, *, settlement_public_id: str, amount_paise: int) -> str:
        """Start a payout and return the provider's reference."""
        ...


class BillingRouter:
    """Routes an order to its payment method (§90)."""

    async def route(self, session: AsyncSession) -> BillingRoute:
        if await get_flag(session, EXTERNAL_PAYMENT_FLAG):
            raise ExternalProviderUnavailableError(
                "The external payment provider flag is on, but no provider is implemented."
            )
        return "MANUAL_EXTERNAL"
