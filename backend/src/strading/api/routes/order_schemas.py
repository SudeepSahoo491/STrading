"""Request models for orders, payment evidence and payment destinations (P6; API_CONTRACT §6,
§7, §4).

Every model rejects unknown fields (``StrictModel``), so a client can never send an amount to
charge, a reward, a status, a ``verified`` flag, a destination for an order or an OCR or
screenshot classification (§0, §50). Amounts are strict integers in paise (no floats).
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from strading.api.routes.product_schemas import CONTENT_TYPE, PUBLIC_ID
from strading.core.envelope import StrictModel

_NO_CONTROL = r"^[^\x00-\x1f\x7f-\x9f]*$"
PublicId = Annotated[str, StringConstraints(pattern=PUBLIC_ID)]
Route = Literal["BANK", "UPI", "QR"]
Note = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=_NO_CONTROL)
]
Utr = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=6, max_length=40, pattern=_NO_CONTROL)
]
# Up to ₹1 crore per order: far above the ₹10,000 listing maximum (a sanity bound only).
AmountPaise = Annotated[int, Field(strict=True, ge=1, le=1_000_000_000)]


class OrderCreateIn(StrictModel):
    """Only the listing and the buyer's route choice (§0A); everything else is the server's."""

    listing_id: PublicId
    payment_route: Route


class FileIn(StrictModel):
    content_type: str = Field(pattern=CONTENT_TYPE)
    # D-067: the client's file name; only its extension is kept, and it must match.
    file_name: str = Field(min_length=3, max_length=255)
    size_bytes: int = Field(strict=True, ge=1, le=1 << 32)


class EvidenceIn(StrictModel):
    """Buyer: UTR, amount paid, route, screenshot. Seller: UTR, amount received, route,
    screenshot (D-060). Stored as typed; never overwritten."""

    utr: Utr
    amount_paise: AmountPaise
    payment_route: Route
    upload_id: PublicId


class SellerEvidenceIn(EvidenceIn):
    """The seller types no amount: it is read from their screenshot (D-111)."""

    amount_paise: AmountPaise | None = None  # type: ignore[assignment]


class CancelIn(StrictModel):
    reason_code: Literal["DESTINATION_NOT_WORKING", "CHANGED_MIND", "OTHER"]
    reason_text: Note | None = None


class NotReceivedIn(StrictModel):
    note: Note | None = None


class AdditionalEvidenceIn(StrictModel):
    upload_ids: list[PublicId] = Field(min_length=1, max_length=5)
    utr: Utr | None = None
    note: Note | None = None


# D-155: the seller's own name for a destination ("PhonePe QR"); display text only.
DestinationLabel = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=40, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class DestinationCreateIn(StrictModel):
    """A saved payment destination (D-062 item 2). Validated again on the server."""

    type: Route
    label: DestinationLabel | None = None
    beneficiary_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    account_number: Annotated[str, StringConstraints(min_length=9, max_length=24)] | None = None
    ifsc: Annotated[str, StringConstraints(min_length=11, max_length=11)] | None = None
    upi_vpa: Annotated[str, StringConstraints(min_length=4, max_length=320)] | None = None
    qr_upload_id: PublicId | None = None

    @model_validator(mode="after")
    def _fields_match_type(self) -> DestinationCreateIn:
        bank = (self.beneficiary_name, self.account_number, self.ifsc)
        if self.type == "BANK":
            if not all(bank) or self.upi_vpa or self.qr_upload_id:
                raise ValueError("A bank destination needs the beneficiary, account and IFSC only.")
        elif self.type == "UPI":
            if not self.upi_vpa or any(bank) or self.qr_upload_id:
                raise ValueError("A UPI destination needs the UPI ID only.")
        elif not self.qr_upload_id or any(bank):
            raise ValueError("A QR destination needs the QR image (and optionally its UPI ID).")
        return self


class DestinationLabelIn(StrictModel):
    """Rename a saved destination (D-155); ``null`` removes the name."""

    label: DestinationLabel | None


class ListingDestinationsIn(StrictModel):
    destination_ids: list[PublicId] = Field(min_length=1, max_length=5)
