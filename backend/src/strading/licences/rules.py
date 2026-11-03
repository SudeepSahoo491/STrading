"""The one rule for whether a licence may be resold now (PDF §6)."""

from __future__ import annotations


def resale_open(
    *,
    status: str,
    resale_allowed: bool,
    transfer_allowed: bool,
    product_status: str,
    verification_status: str | None,
    origin_type: str | None,
) -> bool:
    """An active licence that explicitly allows resale and transfer, on an authorized product
    that is not suspended or frozen. An open moderation case is checked separately."""
    return (
        status == "ACTIVE"
        and resale_allowed
        and transfer_allowed
        and product_status == "APPROVED"
        and verification_status == "ACCEPTED"
        and origin_type not in (None, "UNKNOWN")
    )
