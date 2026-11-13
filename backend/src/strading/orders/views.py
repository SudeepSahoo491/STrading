"""Response models for orders, payment instructions and evidence (API_CONTRACT §6, §7).

* The status is always the backend's; the app re-fetches it and never assumes success (§62).
  The messages are the PDF's: "Payment evidence submitted. Verification pending.",
  "Verifying payment...", "Payment verification pending.", "Payment could not be verified."
  Nothing says "Payment Successful" before ``COMPLETED``.
* The full bank account number and UPI ID are shown **only to the buyer of the order while it
  waits for their payment** (§14: "Seller/payment destination information only when an active
  order is created"); afterwards, and to the seller, only masked values.
* No fraud internals, OCR readings, integrity signals or risk scores (§16, §41, §60).
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal

from strading.core.envelope import MoneyOut, StrictModel

Role = Literal["BUYER", "SELLER"]
Route = Literal["BANK", "UPI", "QR"]
EvidenceState = Literal["NONE", "SUBMITTED", "ACCEPTED", "REJECTED"]
NextAction = Literal[
    "PAY_AND_SUBMIT_EVIDENCE",
    "WAIT_FOR_EVIDENCE_CHECK",
    "WAIT_FOR_SELLER",
    "WAIT_FOR_BUYER",
    "SUBMIT_EVIDENCE",
    "WAIT_FOR_LATE_WINDOW",  # seller, between the deadline and the late window (D-119)
    "WAIT_FOR_VERIFICATION",
    "SUBMIT_ADDITIONAL_EVIDENCE",
    "PAY_REMAINING_AMOUNT",
    "REQUEST_HELP",
    "OPEN_OWNED_ITEM",
    "NONE",
]
# D-080 item 7: the agreed evidence shows less than the order price.
MESSAGE_UNDERPAID: Final = (
    "Payment failed: the amount paid is less than the order price. Pay the remaining amount to "
    "the same payment details and add its evidence. The purchase completes only after the full "
    "amount is verified."
)
# D-068: the evidence did not match automatically; staff look only when a party asks.
MESSAGE_HELD: Final = (
    "The payment details did not match automatically. If you need help, ask for a review."
)
MESSAGE_HELP_REQUESTED: Final = "Help requested. Staff will review the payment details."

MESSAGE_SUBMITTED: Final = "Payment evidence submitted. Verification pending."
MESSAGE_SALE_COMPLETED: Final = "Payment verified. Your sale is complete."
MESSAGES: Final[dict[str, str]] = {
    "AWAITING_BUYER_EVIDENCE": "Pay the exact amount, then submit your payment evidence.",
    "AWAITING_SELLER_EVIDENCE": MESSAGE_SUBMITTED,
    "VERIFYING": "Verifying payment...",
    "UNDER_REVIEW": "Payment verification pending.",
    "FROZEN": "This order is on hold while it is reviewed.",
    "COMPLETED": "Payment verified. Your item is in Owned Things.",
    "REJECTED": "Payment could not be verified.",
    "EXPIRED": "The time to pay for this order has ended.",
    "CANCELLED": "This order was cancelled.",
}


class InstructionOut(StrictModel):
    """The exact payment instruction frozen for this order (§13, §14)."""

    route: Route
    amount: MoneyOut
    order_id: str
    beneficiary_name: str | None
    account_number: str | None  # full only for the buyer while the order awaits payment
    account_last4: str | None
    ifsc: str | None
    upi_vpa: str | None  # full only for the buyer while the order awaits payment
    upi_vpa_masked: str | None
    qr_url: str | None  # short-lived signed URL, buyer only, while the order awaits payment
    expires_at: datetime
    note: str = "Pay exactly this amount."


class PendingOut(StrictModel):
    """What stays pending until the backend completes the order (§62)."""

    product_access: bool
    licence: bool
    reward: bool
    resale_capacity: bool


PENALTY_NOTE = (
    "Pay the seller only the order amount. The outstanding penalty on your account is separate: "
    "it is never paid to the seller and is settled with STrading support."
)


class OutstandingPenaltyOut(StrictModel):
    """The buyer's outstanding penalty when this order was created (owner D-076 item 4)."""

    penalty: MoneyOut
    total_obligation: MoneyOut  # the order amount plus the separate penalty
    payable_to_seller: MoneyOut  # always exactly the order amount
    note: str = PENALTY_NOTE


class LateWindowOut(StrictModel):
    """When a seller who missed the deadline may still send evidence (owner, D-119)."""

    state: Literal["NOT_YET", "LATE", "CLOSED"]
    opens_at: datetime
    closes_at: datetime
    note: str = "Late evidence is always checked by our team before the sale completes."


class OrderOut(StrictModel):
    order_id: str
    role: Role
    status: str
    message: str
    next_action: NextAction
    listing_id: str
    product_id: str
    title: str
    amount: MoneyOut
    payment_route: Route
    purchase_reward: MoneyOut | None  # buyer: shown as pending until COMPLETED (§62)
    seller_bonus: MoneyOut | None  # seller: the ₹5 for genuine evidence (D-062 item 1)
    outstanding_penalty: OutstandingPenaltyOut | None  # buyer only, when one was outstanding
    payment_shortfall: MoneyOut | None  # buyer only: still to pay after an underpayment
    pending: PendingOut
    buyer_evidence_status: EvidenceState
    seller_evidence_status: EvidenceState
    lock_expires_at: datetime
    instruction: InstructionOut | None
    review_request: str | None
    review_case_id: str | None  # the case to send the requested evidence to
    seller_evidence_deadline: datetime | None  # seller: first deduction if nothing arrives
    seller_late_window: LateWindowOut | None  # seller, after the deadline (D-119)
    settlement_status: str | None  # seller only
    created_at: datetime
    completed_at: datetime | None
    cancelled_at: datetime | None
    expired_at: datetime | None
    rejected_at: datetime | None


class OrderSummaryOut(StrictModel):
    order_id: str
    role: Role
    status: str
    next_action: NextAction
    title: str
    amount: MoneyOut
    payment_route: Route
    lock_expires_at: datetime
    seller_evidence_deadline: datetime | None
    settlement_status: str | None  # seller only
    # The buyer's licence from a completed order: the HOME Bought row (PDF §24).
    license_id: str | None
    licence_type_code: str | None
    resale_eligible: bool | None
    created_at: datetime


class OrderListOut(StrictModel):
    items: list[OrderSummaryOut]
    next_cursor: str | None


class VerificationStatusOut(StrictModel):
    order_id: str
    status: str
    message: str
    buyer_evidence_status: EvidenceState
    seller_evidence_status: EvidenceState
    next_action: NextAction


class EvidenceSubmissionOut(StrictModel):
    submission_id: str
    order_id: str
    role: Role
    version_no: int
    status: Literal["SUBMITTED", "ACCEPTED", "REJECTED", "SUPERSEDED"]
    payment_route: Route
    amount: MoneyOut | None  # a seller's is read from the screenshot (D-111)
    created_at: datetime
    message: str


class StatementOut(StrictModel):
    order_id: str
    statement: Literal["PAYMENT_NOT_RECEIVED"]
    message: str


class ReviewEvidenceOut(StrictModel):
    case_id: str
    order_id: str
    received: int
    message: str
