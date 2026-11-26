"""The server-side notification and alert template catalogue (PDF §80; owner decisions D-078;
D-079). Every Message Box text comes from here; clients never supply or configure it.

**Push or Message Box only (§80).** Only the four §80 notifications that the PDF does not mark
"only in the app's side corner message box" or "message/support box" may also be pushed:
payment verified, payment evidence submitted, payment failed and product sold. Everything else
(verification pending, additional evidence, seller evidence overdue, behaviour points, product
listed, reports, support replies, listing decisions, security alerts), every targeted admin
alert and every broadcast is Message Box only.

**No sensitive details (§80).** No text here carries an amount, a UTR, a bank or UPI detail, a
phone number or any fraud internal; a unit test checks it. Targeted admin alerts may show an
amount and an order in the Message Box (never pushed), because an instruction such as "refund
₹X" needs it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from strading.domain.money import money_json

TEMPLATE_VERSION: Final = 1
Category = Literal[
    "ORDER",
    "PAYMENT",
    "REWARD",
    "BEHAVIOUR",
    "REPORT",
    "SUPPORT",
    "SECURITY",
    "LISTING",
    "ACCOUNT",
    "REFUND",
    "ALERT",
    "ANNOUNCEMENT",
]
TargetType = Literal[
    "ORDER", "LISTING", "PRODUCT", "TICKET", "REPORT", "CASE", "REFUND", "REVIEW", "BONUS_RULES"
]
# Templates whose body names the user's own claimed amount (owner D-124). ``{amount}`` is
# filled from the event, never pushed.
AMOUNT_TEMPLATES: Final = frozenset(
    {"PROMOTION_BONUS_CLAIMED", "PURCHASE_REWARD_ADDED", "SALE_REWARD_ADDED"}
)
# Reward messages name the exact ledger amount with its paise (owner, 2026-11-22: "Purchase
# reward added: ₹11.26", "Sale reward added: ₹5.00"), in the title and the body.
EXACT_AMOUNT_TEMPLATES: Final = frozenset({"PURCHASE_REWARD_ADDED", "SALE_REWARD_ADDED"})

# A staff reply inside the user's own support ticket (owner, C-8 amended for V1, D-102): it
# belongs to that ticket's conversation, so it is not a Message Box row and is not counted
# in the Message Box unread count; Customer Care shows it with its own unread dot.
DIRECT_REPLY_TEMPLATE: Final = "SUPPORT_REPLY"


@dataclass(frozen=True, slots=True)
class Template:
    category: Category
    title: str
    body: str
    push: bool = False


SYSTEM_TEMPLATES: Final[dict[str, Template]] = {
    # ---- payments and orders (§62, §63, §80) ----
    "PAYMENT_EVIDENCE_SUBMITTED_BUYER": Template(
        "PAYMENT",
        "Payment evidence submitted",
        "Payment evidence submitted. Verification pending.",
        push=True,
    ),
    "PAYMENT_EVIDENCE_SUBMITTED_SELLER": Template(
        "PAYMENT",
        "Payment evidence submitted",
        "The buyer submitted payment evidence for your sale. Please submit your payment "
        "confirmation from the order page.",
        push=True,
    ),
    "VERIFICATION_PENDING": Template(
        "PAYMENT", "Payment verification pending", "Payment verification pending."
    ),
    "VERIFICATION_HELD": Template(
        "PAYMENT",
        "Payment verification pending",
        "The payment details could not be matched automatically. You can ask for help from "
        "the order page.",
    ),
    "PAYMENT_UNDER_REVIEW": Template(
        "PAYMENT",
        "Payment verification pending",
        "Our team is reviewing the payment details of your order.",
    ),
    "PAYMENT_VERIFIED": Template(
        "PAYMENT",
        "Payment verified",
        "Payment verified. Your purchase is complete and available in Owned Things.",
        push=True,
    ),
    "PRODUCT_SOLD": Template(
        "ORDER", "Product sold", "Your product was sold. The sale is complete.", push=True
    ),
    "PAYMENT_FAILED": Template(
        "PAYMENT", "Payment failed", "Payment could not be verified.", push=True
    ),
    # D-080 item 8: a resale-capacity credit, never cash (Message Box only).
    "MILESTONE_CLAIMED": Template(
        "REWARD",
        "Referral milestone claimed",
        "Your referral milestone box is claimed. It raises the value you can list products for. "
        "It is not cash and cannot be withdrawn.",
    ),
    # D-080 item 7: a "payment failed" notification (push allowed); no amount in the text, the
    # order page shows what is still to pay.
    "PAYMENT_UNDERPAID": Template(
        "PAYMENT",
        "Payment failed",
        "The amount paid is less than the order price. Pay the remaining amount from the order "
        "page to complete your purchase.",
        push=True,
    ),
    "ADDITIONAL_EVIDENCE_REQUIRED": Template(
        "PAYMENT",
        "Additional payment evidence required",
        "Please add the requested payment evidence from the order page.",
    ),
    "SELLER_EVIDENCE_OVERDUE": Template(
        "PAYMENT",
        "Seller payment evidence overdue",
        "Your payment confirmation for a sale is overdue. The order page shows when you can "
        "still send it.",
    ),
    # D-119: the late window ended without the seller's evidence.
    "SELLER_LATE_WINDOW_CLOSED_SELLER": Template(
        "PAYMENT",
        "Time to send evidence has ended",
        "The time to send your payment confirmation for this sale has ended. Our team will "
        "review the order.",
    ),
    "SELLER_LATE_WINDOW_CLOSED_BUYER": Template(
        "PAYMENT",
        "Payment verification pending",
        "The seller did not confirm your payment in time. Our team will review the order.",
    ),
    # ---- behaviour (§21A, §80) ----
    "BEHAVIOUR_POINTS_INCREASED": Template(
        "BEHAVIOUR",
        "Behaviour points changed",
        "Your behaviour points increased. Tap to see your behaviour history.",
    ),
    "BEHAVIOUR_POINTS_DECREASED": Template(
        "BEHAVIOUR",
        "Behaviour points changed",
        "Your behaviour points decreased. Tap to see your behaviour history and the rules.",
    ),
    "ACCOUNT_RESTRICTED": Template(
        "ACCOUNT",
        "Account restricted",
        "Your account is restricted while our team reviews it. You can still see your history "
        "and rewards and contact Customer Care.",
    ),
    "ACCOUNT_OBLIGATION_RECORDED": Template(
        "ACCOUNT",
        "Account obligation recorded",
        "An obligation was recorded on your account. Contact Customer Care for details.",
    ),
    # ---- rewards (owner D-078: reward messages go to the Message Box) ----
    "PURCHASE_REWARD_ADDED": Template(
        "REWARD", "Purchase reward added: {amount}", "Purchase reward added: {amount}"
    ),
    "SALE_REWARD_ADDED": Template(
        "REWARD", "Sale reward added: {amount}", "Sale reward added: {amount}"
    ),
    "REWARD_ADJUSTED": Template(
        "REWARD",
        "Reward adjusted",
        "One of your rewards was adjusted. Tap to see your reward history.",
    ),
    "COMMISSION_CONFIRMED": Template(
        "REWARD",
        "Referral commission confirmed",
        "A referral commission was confirmed. Tap to see your commission history.",
    ),
    "PROMOTION_BONUS_GRANTED": Template(
        "REWARD",
        "Promotional bonus added",
        "A promotional bonus was added to your resale listing limit. It is not cash.",
    ),
    # Owner D-124: shown after the user claims the bonus; the app opens the rule book from it.
    "PROMOTION_BONUS_CLAIMED": Template(
        "REWARD",
        "Bonus claimed",
        "You have claimed {amount}. You can use it during your product listing. You can read "
        "the rule book from here.",
    ),
    # ---- listings and products (message box only) ----
    "LISTING_APPROVED": Template(
        "LISTING", "Listing approved", "Your product was approved for the marketplace."
    ),
    "LISTING_REJECTED": Template(
        "LISTING",
        "Listing rejected",
        "Your product was not approved. Open the product for details.",
    ),
    # D-155: the third buyer cancellation ended the listing; the note names the main reason.
    "LISTING_ENDED_CANCELLATIONS": Template(
        "LISTING",
        "Listing ended",
        "Three buyers cancelled their orders for this listing, so it has ended. Its selling limit "
        "is available again.",
    ),
    # D-156: the same, when the listing's own product was deleted with it.
    "LISTING_ENDED_CANCELLATIONS_DELETED": Template(
        "LISTING",
        "Listing ended",
        "Three buyers cancelled their orders for this listing, so it has ended. Its selling limit "
        "is available again. Its product was deleted from STrading; to sell it again, upload it "
        "again.",
    ),
    # D-156: nobody bought the listing within its time for sale.
    "LISTING_ENDED_UNSOLD": Template(
        "LISTING",
        "Listing ended",
        "Nobody bought this listing within its time for sale, so it has ended. Its selling limit "
        "is available again.",
    ),
    "LISTING_ENDED_UNSOLD_DELETED": Template(
        "LISTING",
        "Listing ended",
        "Nobody bought this listing within its time for sale, so it has ended. Its selling limit "
        "is available again. Its product was deleted from STrading; to sell it again, upload it "
        "again.",
    ),
    "LISTING_BLOCKED": Template(
        "LISTING",
        "Listing cancelled",
        "Your listing was cancelled after a report. Its selling limit is available again.",
    ),
    # ---- reports (message box, report section) ----
    "REPORT_RECEIVED": Template(
        "REPORT",
        "Report received",
        "Thank you. Your report was received and will be reviewed.",
    ),
    "REPORT_RESOLVED": Template(
        "REPORT",
        "Report resolved",
        "Your report was reviewed. Thank you for helping keep the marketplace safe.",
    ),
    # ---- support (message box only, C-010 via D-078) ----
    "SUPPORT_REPLY": Template(
        "SUPPORT", "Customer Care replied", "Customer Care replied to your ticket."
    ),
    # ---- security (message box only) ----
    "ACCOUNT_SECURITY_ALERT": Template(
        "SECURITY",
        "Account security alert",
        "Your account was signed in on a device. If this was not you, contact Customer Care.",
    ),
    "SESSION_REPLACED_ALERT": Template(
        "SECURITY",
        "Account security alert",
        "Your account was signed in on another device, so your earlier session ended.",
    ),
    # D-130: payment destinations change without an SMS step-up, so every change is announced.
    "PAYMENT_DESTINATION_CHANGED": Template(
        "SECURITY",
        "Payment destination changed",
        "A payment destination on your account was added, removed or reactivated. If this was "
        "not you, contact Customer Care at once.",
    ),
    # Q-072: a website password recovered with an SMS code alone is always announced.
    "PASSWORD_RECOVERED_ALERT": Template(
        "SECURITY",
        "Website sign-in reset",
        "Your website sign-in was reset with an SMS code. For your safety, payment "
        "destinations can't be changed for a few days. If this was not you, contact Customer "
        "Care at once.",
    ),
    # ---- refunds (§64 "notify users") ----
    "REFUND_CASE_OPENED": Template(
        "REFUND",
        "Refund request under review",
        "Our team opened a refund case for your order and is investigating.",
    ),
    "REFUND_CASE_RESOLVED": Template(
        "REFUND", "Refund case resolved", "The refund case for your order was resolved."
    ),
    "REFUND_CASE_REJECTED": Template(
        "REFUND",
        "Refund case closed",
        "The refund case for your order was closed without a refund.",
    ),
}

# ---- targeted admin alerts (owner D-078): read-only, Message Box only ----------------------------
AlertCode = Literal[
    "REFUND_INSTRUCTION",
    "AMOUNT_DUE",
    "PAYMENT_REVIEW_RESULT",
    "EVIDENCE_REQUEST",
    "ACCOUNT_NOTICE",
    "GENERAL_NOTICE",
    "LISTING_CONDUCT_WARNING",
]
_ORDER = r"^ORD-[0-9A-HJKMNP-TV-Z]{12}$"
_CASE = r"^[A-Z]{3,4}-[0-9A-HJKMNP-TV-Z]{12}$"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class AlertParams(BaseModel):
    """The only values an alert may carry; server-validated, never free-form markup."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    order_id: Annotated[str, StringConstraints(pattern=_ORDER)] | None = None
    case_id: Annotated[str, StringConstraints(pattern=_CASE)] | None = None
    amount_paise: int | None = Field(default=None, strict=True, gt=0, le=9_223_372_036_854_775_807)
    note: Note | None = None


@dataclass(frozen=True, slots=True)
class AlertTemplate:
    title: str
    body: str
    required: frozenset[str]


ALERT_TEMPLATES: Final[dict[str, AlertTemplate]] = {
    "REFUND_INSTRUCTION": AlertTemplate(
        "Refund instruction",
        "Please refund {amount} to the buyer of order {order_id} through the original bank or "
        "UPI route, then upload the refund evidence in the app.",
        frozenset({"order_id", "amount_paise", "case_id"}),
    ),
    "AMOUNT_DUE": AlertTemplate(
        "Amount due",
        "An amount of {amount} is due for order {order_id}. Contact Customer Care before paying.",
        frozenset({"order_id", "amount_paise"}),
    ),
    "PAYMENT_REVIEW_RESULT": AlertTemplate(
        "Payment review result",
        "The payment review for order {order_id} is complete. Open the order for its status.",
        frozenset({"order_id"}),
    ),
    "EVIDENCE_REQUEST": AlertTemplate(
        "Evidence requested",
        "Please provide the requested evidence for {case_id} through Customer Care.",
        frozenset({"case_id"}),
    ),
    "ACCOUNT_NOTICE": AlertTemplate(
        "Account information",
        "There is an update about your account. Contact Customer Care if you have questions.",
        frozenset(),
    ),
    "GENERAL_NOTICE": AlertTemplate(
        "Message from Customer Care", "Customer Care sent you a message.", frozenset()
    ),
    # D-156: the Super Admin's warning on a seller conduct case.
    "LISTING_CONDUCT_WARNING": AlertTemplate(
        "Warning about your listings",
        "You have cancelled many listings without a sale, or created listings too quickly "
        "({case_id}). Please list only items you mean to sell. If this continues, your account "
        "may be blocked.",
        frozenset({"case_id"}),
    ),
}


def render_alert(code: str, params: AlertParams) -> tuple[str, str]:
    """The alert's title and body, rendered only from the catalogue and validated params."""
    template = ALERT_TEMPLATES.get(code)
    if template is None:
        raise ValueError("unknown alert template")
    given = {name for name, value in params.model_dump().items() if value is not None}
    missing = template.required - given
    if missing:
        raise ValueError(f"missing alert values: {sorted(missing)}")
    if params.note is not None and _CONTROL.search(params.note):
        raise ValueError("the note contains control characters")
    amount = (
        None if params.amount_paise is None else str(money_json(params.amount_paise)["display"])
    )
    body = template.body.format(
        amount=amount or "", order_id=params.order_id or "", case_id=params.case_id or ""
    )
    if params.note:
        body = f"{body}\n\n{params.note}"
    return template.title, body


# ---- broadcasts (owner D-078): read-only announcements -------------------------------------------
BroadcastCode = Literal["ANNOUNCEMENT", "NEW_VERSION", "MAINTENANCE"]
BROADCAST_CODES: Final = frozenset({"ANNOUNCEMENT", "NEW_VERSION", "MAINTENANCE"})
