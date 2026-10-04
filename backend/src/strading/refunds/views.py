"""Response models for refund cases (PDF §64; D-078). Server values only."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from strading.core.envelope import MoneyOut, StrictModel

RefundStatus = Literal[
    "INVESTIGATING",
    "AWAITING_SELLER_REFUND",
    "REFUND_VERIFIED",
    "SELLER_DEFAULTED",
    "RESOLVED",
    "REJECTED",
]


class RefundEvidenceOut(StrictModel):
    evidence_id: str
    status: Literal["PROCESSING", "ACCEPTED", "REJECTED"]
    created_at: datetime


class RefundCaseOut(StrictModel):
    refund_id: str
    role: Literal["BUYER", "SELLER"]
    kind: Literal["REFUND", "PRICING_DISPUTE"]
    status: RefundStatus
    order_id: str
    refund_amount: MoneyOut | None
    amount_on_hold: MoneyOut | None
    message: str
    evidence: list[RefundEvidenceOut]
    created_at: datetime
    updated_at: datetime


class RefundListOut(StrictModel):
    items: list[RefundCaseOut]


class RefundEvidenceSubmittedOut(StrictModel):
    refund_id: str
    received: int
    message: str = "Thank you. Our team will verify the refund evidence."
