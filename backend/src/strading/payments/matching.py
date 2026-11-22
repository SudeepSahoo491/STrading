"""PaymentMatchService: the deterministic buyer ↔ seller evidence comparison (owner decision
D-060, an explicit owner V1 exception to PDF §1, §15 and §91 rule 3).

**What this is.** A pure function over facts the verification service gathered from the
database (typed fields, OCR readings, integrity results, reuse lookups, fraud signals and
account states). It compares what two parties submitted and what their screenshots show. **It
is not bank or payment confirmation and never proves that money moved.**

**Outcome.** Every control is ``PASS``, ``FAIL`` (a contradiction) or ``INCONCLUSIVE``
(unreadable, uncertain or missing). The result is ``MATCHED`` only when every control passes;
any ``FAIL`` makes it ``MISMATCHED``, otherwise any ``INCONCLUSIVE`` makes it ``INCONCLUSIVE``.
Both of the latter send the order to staff review; nothing here ever rejects an order, and one
heuristic never punishes anyone (§40).

The controls, in the order of D-060:

1. ``UTR_MATCH``: buyer UTR = seller UTR after canonical normalization;
2. ``AMOUNTS_MATCH``: buyer amount = seller amount;
3. ``BUYER_AMOUNT_EQUALS_ORDER`` and 4. ``SELLER_AMOUNT_EQUALS_ORDER``: exact (an underpayment
   or an overpayment never completes automatically);
5. ``OCR_CONSISTENT_BUYER`` / ``OCR_CONSISTENT_SELLER``: OCR must confidently read the UTR and
   the amount, and every confidently read value must agree with the typed value;
6. ``ROUTE_MATCHES_INSTRUCTION``: both routes equal the frozen instruction's route (a UPI QR
   code is paid through UPI, so an OCR reading of ``UPI`` is consistent with ``QR``);
7. ``UTR_UNIQUE``; 8. ``EVIDENCE_NOT_REUSED`` (the same file on another order, or a
   reference read by OCR that belongs to another order); 9. ``EVIDENCE_NOT_IDENTICAL``
   (buyer and seller sent the same file);
10. ``NO_SELF_TRADE``; 11. ``NO_RELATED_ACCOUNT``; 12. ``NO_CIRCULAR_TRADING``;
13. ``ACCOUNTS_IN_GOOD_STANDING``; 14. ``SELLER_EVIDENCE_ON_TIME``;
15. ``NO_NOT_RECEIVED_STATEMENT``; 16. ``NO_BLOCKING_RISK_SIGNAL`` and ``INTEGRITY_CLEAN``.

**More screenshot fields (owner, D-080 item 4; supersedes D-058's "never compare the date").**
Where a screenshot shows them confidently, OCR values are also compared with the frozen
instruction, with the other party's screenshot and with the order:

17. ``OCR_TRANSACTION_SUCCESSFUL``: a screenshot that reads *failed* is a contradiction; one that
    reads *pending* is uncertain;
18. ``PAYEE_MATCHES_INSTRUCTION``: the payee's UPI ID (against the masked instruction ID), masked
    account digits, IFSC and name agree with the frozen instruction;
19. ``TRANSACTION_DATE_PLAUSIBLE``: the transaction date (and time) is not before the order was
    created, not in the future, and the same on both screenshots; the two times agree within the
    policy's ``time_tolerance_minutes`` (D-113);
20. ``PAYER_CONSISTENT``: both screenshots name the same payer (name, UPI ID, account digits).

A field the screenshot does not show is not a failure (the UTR and the amount stay the required
OCR fields). References are compared after folding the letters OCR confuses with digits (O/0,
I/L/1, S/5, B/8) on both sides, so an alphanumeric bank reference is not misread as a mismatch.

**Amount-only mismatch (owner, P9 D-078; changes D-068 for this one case).** When both parties
report the same UTR and the same amount, every other control passes (so the screenshots agree
with the typed values and with each other), and only the amount differs from the order amount,
``amount_only_mismatch`` is true: the verification service then opens an admin review case by
itself. It still never adds, deducts or completes anything automatically.

**UTR, amount, date and time first (owner, D-151, 2026-11-23).** The decisive facts are the UTR
both parties typed (and at least one screenshot shows, with none contradicting it), the amount
the buyer typed against the order, and the transaction date and time, together with the
security controls (reuse, integrity, self-trade, related accounts, a failed transaction, account
standing, deadlines). Everything else a screenshot shows is a ``NOTE``: recorded for staff,
never blocking — the payee's and payer's names and UPI IDs (apps mask UPI IDs from the left, and
OCR may drop the mask), the amount on the buyer's screenshot, an unreadable seller amount, the
route an app names, and the non-blocking pair signals (``REPEATED_PAIR`` and
``RECIPROCAL_TRADE``; the same two accounts are instead limited to 2 orders a day at Buy).
**One protection stays (owner):** when the seller's own screenshot shows an amount, it must
equal the order amount, so a buyer who pays less but types the full price is still held.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Final, Literal

# NOTE (D-151): a difference recorded for staff that never blocks completion.
Outcome = Literal["PASS", "FAIL", "INCONCLUSIVE", "NOTE"]
_PASSING: Final = frozenset({"PASS", "NOTE"})
MatchResultCode = Literal["MATCHED", "MISMATCHED", "INCONCLUSIVE"]
# Indian apps show Indian Standard Time (A-001); a fixed offset needs no time-zone database.
IST: Final = timezone(timedelta(hours=5, minutes=30))
_CONFUSIONS: Final = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"})
# Words that are not part of a person's name on payment screenshots (honorifics, account and
# bank words), ignored when two names are compared.
_NAME_NOISE: Final = frozenset(
    {
        "MRS", "SHRI", "SMT", "MISS", "MASTER", "BANK", "LTD", "PVT", "LIMITED", "SAVINGS",
        "CURRENT", "ACCOUNT", "STATE", "INDIA", "NATIONAL", "PUNJAB", "BARODA", "CANARA",
        "UNION", "HDFC", "ICICI", "AXIS", "KOTAK", "IDFC", "YES", "INDUSIND", "FEDERAL", "SBI",
        "PNB", "PAYTM", "AIRTEL", "FINO", "FIRST", "PAYMENTS", "SMALL", "FINANCE",
    }
)  # fmt: skip

SIGNAL_GROUPS: Final[dict[str, frozenset[str]]] = {
    "NO_SELF_TRADE": frozenset({"SELF_TRADE", "SELF_TRADE_REPURCHASE"}),
    "NO_RELATED_ACCOUNT": frozenset({"SHARED_DEVICE", "SHARED_PAYOUT_DESTINATION"}),
    "NO_CIRCULAR_TRADING": frozenset({"RECIPROCAL_TRADE", "CIRCULAR_TRADE"}),
}


@dataclass(frozen=True, slots=True)
class OcrFacts:
    status: str  # READ, PARTIAL, UNREADABLE, FAILED
    utr: str | None
    utr_confidence: int | None
    amount_paise: int | None
    amount_confidence: int | None
    route: str | None
    route_confidence: int | None
    # D-080 item 4: read only where the screenshot shows them.
    txn_date: date | None = None
    txn_time: time | None = None
    datetime_confidence: int | None = None
    payer_name: str | None = None
    payer_name_confidence: int | None = None
    payer_vpa: str | None = None
    payer_account_last4: str | None = None
    payer_identifier_confidence: int | None = None
    payee_name: str | None = None
    payee_name_confidence: int | None = None
    payee_vpa: str | None = None
    payee_account_last4: str | None = None
    payee_ifsc: str | None = None
    payee_identifier_confidence: int | None = None
    transaction_status: str | None = None
    transaction_status_confidence: int | None = None


@dataclass(frozen=True, slots=True)
class InstructionFacts:
    """The frozen instruction's non-secret details (the full UPI ID stays encrypted; its masked
    form keeps the first two characters and the handle)."""

    beneficiary_name: str | None = None
    account_last4: str | None = None
    ifsc: str | None = None
    vpa_masked: str | None = None


@dataclass(frozen=True, slots=True)
class IntegrityFacts:
    status: str  # CLEAN, SUSPICIOUS, INCONCLUSIVE, FAILED
    risk_score: int


@dataclass(frozen=True, slots=True)
class SideEvidence:
    role: Literal["BUYER", "SELLER"]
    utr: str
    amount_paise: int | None  # None: a seller's screenshot gave no confident amount (D-111)
    route: str
    ocr: OcrFacts | None
    integrity: IntegrityFacts | None


@dataclass(frozen=True, slots=True)
class SignalFact:
    code: str
    blocking: bool


@dataclass(frozen=True, slots=True)
class MatchFacts:
    order_amount_paise: int
    instruction_route: str
    buyer: SideEvidence
    seller: SideEvidence
    utr_used_elsewhere: bool
    buyer_file_reused: bool
    seller_file_reused: bool
    identical_evidence: bool
    signals: Sequence[SignalFact]
    accounts_in_good_standing: bool
    seller_evidence_on_time: bool
    not_received_statement: bool
    ocr_min_confidence: int
    integrity_block_score: int
    integrity_review_score: int
    amount_tolerance_paise: int = 0
    time_tolerance_minutes: int | None = None  # None: times are not compared
    instruction: InstructionFacts = field(default_factory=InstructionFacts)
    order_created_at: datetime | None = None
    now: datetime | None = None


@dataclass(frozen=True, slots=True)
class Check:
    code: str
    outcome: Outcome
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class MatchResult:
    result: MatchResultCode
    checks: tuple[Check, ...] = field(default_factory=tuple)

    @property
    def review_reasons(self) -> list[str]:
        return [
            check.reason or check.code for check in self.checks if check.outcome not in _PASSING
        ]

    @property
    def notes(self) -> list[str]:
        """D-151: differences recorded for staff that did not block."""
        return [check.reason or check.code for check in self.checks if check.outcome == "NOTE"]

    def as_json(self) -> list[dict[str, str | None]]:
        return [
            {"code": check.code, "outcome": check.outcome, "reason": check.reason}
            for check in self.checks
        ]


def _family(route: str | None) -> str | None:
    """UPI and QR are both UPI payments; a screenshot rarely tells them apart."""
    if route is None:
        return None
    return "UPI" if route in {"UPI", "QR"} else route


def _equals(label: str, a: object, b: object) -> Check:
    return Check(label, "PASS") if a == b else Check(label, "FAIL", f"{label}_FAILED")


def _within_tolerance(amount: int, expected: int, tolerance: int) -> bool:
    """Equal, or below by no more than a payment app's small charge. Never above (D-112)."""
    return 0 <= expected - amount <= tolerance


def _amount_vs_order(
    label: str, amount: int | None, order_amount: int, tolerance: int = 0
) -> Check:
    if amount is None:
        # D-151: the seller types no amount; an unreadable seller screenshot amount is a NOTE
        # (the buyer's typed amount and the UTR decide). The buyer's amount is always typed.
        if label == "SELLER_AMOUNT_EQUALS_ORDER":
            return Check(label, "NOTE", "SELLER_AMOUNT_UNREADABLE")
        return Check(label, "INCONCLUSIVE", "AMOUNT_UNREADABLE")
    if _within_tolerance(amount, order_amount, tolerance):
        return Check(label, "PASS")
    reason = "UNDERPAYMENT" if amount < order_amount else "OVERPAYMENT"
    return Check(label, "FAIL", reason)


def _confident_utr(ocr: OcrFacts | None, minimum: int) -> bool:
    return (
        ocr is not None
        and ocr.status not in {"UNREADABLE", "FAILED"}
        and ocr.utr is not None
        and (ocr.utr_confidence or 0) >= minimum
    )


def _ocr_check(side: SideEvidence, minimum: int, tolerance: int = 0) -> Check:  # noqa: PLR0911 - ordered checks
    """D-151: a screenshot UTR that contradicts the typed UTR is a contradiction (FAIL); every
    other difference or gap on one screenshot is a NOTE (the UTR on the screenshots as a whole is
    ``SCREENSHOT_SHOWS_UTR``; the seller's amount is ``SELLER_AMOUNT_EQUALS_ORDER``)."""
    label = f"OCR_CONSISTENT_{side.role}"
    ocr = side.ocr
    if ocr is None or ocr.status in {"UNREADABLE", "FAILED"}:
        return Check(label, "NOTE", "OCR_UNREADABLE")
    confident_utr = _confident_utr(ocr, minimum)
    confident_amount = ocr.amount_paise is not None and (ocr.amount_confidence or 0) >= minimum
    if confident_utr and _fold(ocr.utr) != _fold(side.utr):
        return Check(label, "FAIL", "OCR_UTR_MISMATCH")
    if (
        confident_amount
        and side.amount_paise is not None
        and not _within_tolerance(ocr.amount_paise or 0, side.amount_paise, tolerance)
    ):
        # The buyer's typed amount decides for the buyer; the seller's own screenshot is the
        # seller's protection (owner, D-151), so a seller-side difference stays a contradiction.
        return Check(label, "FAIL" if side.role == "SELLER" else "NOTE", "OCR_AMOUNT_MISMATCH")
    confident_route = ocr.route is not None and (ocr.route_confidence or 0) >= minimum
    if confident_route and _family(ocr.route) != _family(side.route):
        return Check(label, "NOTE", "OCR_ROUTE_MISMATCH")
    if not confident_utr:
        return Check(label, "NOTE", "OCR_UTR_UNREADABLE")
    if not confident_amount:
        return Check(label, "NOTE", "OCR_AMOUNT_UNREADABLE")
    return Check(label, "PASS")


def _utr_on_screenshot(facts: MatchFacts) -> Check:
    """D-151: at least one screenshot shows the typed UTR (none contradicts it: that is
    ``OCR_CONSISTENT_*``)."""
    minimum = facts.ocr_min_confidence
    if any(_confident_utr(side.ocr, minimum) for side in (facts.buyer, facts.seller)):
        return Check("SCREENSHOT_SHOWS_UTR", "PASS")
    return Check("SCREENSHOT_SHOWS_UTR", "INCONCLUSIVE", "OCR_UTR_UNREADABLE")


def _fold(reference: str | None) -> str:
    return (reference or "").upper().translate(_CONFUSIONS)


def _confident(value: object, confidence: int | None, minimum: int) -> bool:
    return value is not None and (confidence or 0) >= minimum


def _name_tokens(name: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[A-Z]+", name.upper())
        if len(token) >= 3 and token not in _NAME_NOISE
    }


def names_conflict(a: str, b: str) -> bool:
    """True only when two readable names share no word (a truncated or initialled name, such
    as ``R KUMAR`` against ``RAHUL KUMAR`` or ``RAHUL KUMA``, still agrees)."""
    left, right = _name_tokens(a), _name_tokens(b)
    if not left or not right:
        return False  # nothing comparable: not a contradiction
    return not any(x.startswith(y) or y.startswith(x) for x in left for y in right)


def vpa_matches_masked(vpa: str, masked: str) -> bool:
    """``rahul.sharma@okaxis`` agrees with the masked ``ra***@okaxis``. Payment apps mask
    UPI IDs from the LEFT (``••••busi@okaxis``) and OCR may drop the mask, so a screenshot's
    local part can be just the end of the ID: only the handle is comparable (D-151)."""
    _, _, handle = vpa.lower().partition("@")
    _, _, masked_handle = masked.lower().partition("@")
    return handle == masked_handle


def _status_check(facts: MatchFacts) -> Check:
    outcome: Outcome = "PASS"
    reason: str | None = None
    for side in (facts.buyer, facts.seller):
        ocr = side.ocr
        if ocr is None or not _confident(
            ocr.transaction_status, ocr.transaction_status_confidence, facts.ocr_min_confidence
        ):
            continue
        if ocr.transaction_status == "FAILED":
            return Check("OCR_TRANSACTION_SUCCESSFUL", "FAIL", f"OCR_TXN_FAILED_{side.role}")
        if ocr.transaction_status == "PENDING" and outcome == "PASS":
            outcome, reason = "INCONCLUSIVE", f"OCR_TXN_PENDING_{side.role}"
    return Check("OCR_TRANSACTION_SUCCESSFUL", outcome, reason)


def _payee_check(facts: MatchFacts) -> Check:
    minimum, given = facts.ocr_min_confidence, facts.instruction
    for side in (facts.buyer, facts.seller):
        ocr = side.ocr
        if ocr is None:
            continue
        identified = (ocr.payee_identifier_confidence or 0) >= minimum
        if (
            identified
            and ocr.payee_vpa
            and given.vpa_masked
            and not vpa_matches_masked(ocr.payee_vpa, given.vpa_masked)
        ):
            return Check("PAYEE_MATCHES_INSTRUCTION", "NOTE", "OCR_PAYEE_UPI_MISMATCH")
        if (
            identified
            and ocr.payee_account_last4
            and given.account_last4
            and ocr.payee_account_last4 != given.account_last4
        ):
            return Check("PAYEE_MATCHES_INSTRUCTION", "NOTE", "OCR_PAYEE_ACCOUNT_MISMATCH")
        if (
            identified
            and ocr.payee_ifsc
            and given.ifsc
            and ocr.payee_ifsc.upper() != given.ifsc.upper()
        ):
            return Check("PAYEE_MATCHES_INSTRUCTION", "NOTE", "OCR_PAYEE_IFSC_MISMATCH")
        if (
            _confident(ocr.payee_name, ocr.payee_name_confidence, minimum)
            and given.beneficiary_name
            and names_conflict(str(ocr.payee_name), given.beneficiary_name)
        ):
            return Check("PAYEE_MATCHES_INSTRUCTION", "NOTE", "OCR_PAYEE_NAME_MISMATCH")
    return Check("PAYEE_MATCHES_INSTRUCTION", "PASS")


def _date_check(facts: MatchFacts) -> Check:  # noqa: PLR0911 - ordered checks
    if facts.order_created_at is None or facts.now is None:
        return Check("TRANSACTION_DATE_PLAUSIBLE", "PASS")
    created = facts.order_created_at.astimezone(IST)
    today = facts.now.astimezone(IST).date()
    dates: list[date] = []
    moments: list[datetime] = []
    for side in (facts.buyer, facts.seller):
        ocr = side.ocr
        txn_date = None if ocr is None else ocr.txn_date
        if ocr is None or txn_date is None:
            continue
        if (ocr.datetime_confidence or 0) < facts.ocr_min_confidence:
            continue
        if txn_date < created.date():
            return Check("TRANSACTION_DATE_PLAUSIBLE", "FAIL", f"OCR_DATE_BEFORE_ORDER_{side.role}")
        if txn_date > today:
            return Check("TRANSACTION_DATE_PLAUSIBLE", "FAIL", f"OCR_DATE_IN_FUTURE_{side.role}")
        if txn_date == created.date() and ocr.txn_time is not None:
            # Minute precision: screenshots show hours and minutes.
            shown = datetime.combine(txn_date, ocr.txn_time.replace(second=0), IST)
            if shown < created.replace(second=0, microsecond=0):
                return Check(
                    "TRANSACTION_DATE_PLAUSIBLE", "FAIL", f"OCR_TIME_BEFORE_ORDER_{side.role}"
                )
        dates.append(txn_date)
        if ocr.txn_time is not None:
            moments.append(datetime.combine(txn_date, ocr.txn_time.replace(second=0), IST))
    if len(set(dates)) > 1:
        return Check("TRANSACTION_DATE_PLAUSIBLE", "FAIL", "OCR_DATE_MISMATCH")
    limit = facts.time_tolerance_minutes
    if (
        limit is not None
        and len(moments) == 2
        and abs(moments[0] - moments[1]) > timedelta(minutes=limit)
    ):
        return Check("TRANSACTION_DATE_PLAUSIBLE", "FAIL", "OCR_TIME_MISMATCH")
    return Check("TRANSACTION_DATE_PLAUSIBLE", "PASS")


def _payer_check(facts: MatchFacts) -> Check:
    buyer, seller, minimum = facts.buyer.ocr, facts.seller.ocr, facts.ocr_min_confidence
    if buyer is None or seller is None:
        return Check("PAYER_CONSISTENT", "PASS")
    if (
        _confident(buyer.payer_name, buyer.payer_name_confidence, minimum)
        and _confident(seller.payer_name, seller.payer_name_confidence, minimum)
        and names_conflict(str(buyer.payer_name), str(seller.payer_name))
    ):
        return Check("PAYER_CONSISTENT", "NOTE", "OCR_PAYER_NAME_MISMATCH")
    identified = (buyer.payer_identifier_confidence or 0) >= minimum and (
        seller.payer_identifier_confidence or 0
    ) >= minimum
    if (
        identified
        and buyer.payer_vpa
        and seller.payer_vpa
        and buyer.payer_vpa.lower() != seller.payer_vpa.lower()
    ):
        return Check("PAYER_CONSISTENT", "NOTE", "OCR_PAYER_UPI_MISMATCH")
    if (
        identified
        and buyer.payer_account_last4
        and seller.payer_account_last4
        and buyer.payer_account_last4 != seller.payer_account_last4
    ):
        return Check("PAYER_CONSISTENT", "NOTE", "OCR_PAYER_ACCOUNT_MISMATCH")
    return Check("PAYER_CONSISTENT", "PASS")


def _integrity_check(facts: MatchFacts) -> Check:
    worst: Outcome = "PASS"
    reason: str | None = None
    for side in (facts.buyer, facts.seller):
        integrity = side.integrity
        if integrity is None or integrity.status in {"FAILED", "INCONCLUSIVE"}:
            if worst == "PASS":
                worst, reason = "INCONCLUSIVE", f"INTEGRITY_UNCERTAIN_{side.role}"
            continue
        if integrity.status == "SUSPICIOUS" or integrity.risk_score >= facts.integrity_block_score:
            return Check("INTEGRITY_CLEAN", "FAIL", f"INTEGRITY_SUSPICIOUS_{side.role}")
        if integrity.risk_score >= facts.integrity_review_score and worst == "PASS":
            worst, reason = "INCONCLUSIVE", f"INTEGRITY_UNCERTAIN_{side.role}"
    return Check("INTEGRITY_CLEAN", worst, reason)


def _signal_check(label: str, codes: frozenset[str], signals: Sequence[SignalFact]) -> Check:
    hits = sorted({s.code for s in signals if s.code in codes and s.blocking})
    if hits:
        return Check(label, "FAIL", hits[0])
    # D-151: a non-blocking signal of the group (RECIPROCAL_TRADE) is recorded, never blocking.
    notes = sorted({s.code for s in signals if s.code in codes})
    if notes:
        return Check(label, "NOTE", notes[0])
    return Check(label, "PASS")


def _other_blocking(signals: Sequence[SignalFact]) -> Check:
    grouped = set().union(*SIGNAL_GROUPS.values())
    hits = sorted({s.code for s in signals if s.blocking and s.code not in grouped})
    if hits:
        return Check("NO_BLOCKING_RISK_SIGNAL", "FAIL", hits[0])
    return Check("NO_BLOCKING_RISK_SIGNAL", "PASS")


def _amounts_agree(buyer: int | None, seller: int | None, tolerance: int) -> Check:
    if buyer is None:
        return Check("AMOUNTS_MATCH", "INCONCLUSIVE", "AMOUNT_UNREADABLE")
    if seller is None:  # D-151: the seller's screenshot showed no amount; the UTR decides
        return Check("AMOUNTS_MATCH", "NOTE", "SELLER_AMOUNT_UNREADABLE")
    if abs(buyer - seller) <= tolerance:
        return Check("AMOUNTS_MATCH", "PASS")
    return Check("AMOUNTS_MATCH", "FAIL", "AMOUNTS_MATCH_FAILED")


def match(facts: MatchFacts) -> MatchResult:
    """Run every D-060 control. Pure and deterministic."""
    buyer, seller = facts.buyer, facts.seller
    tolerance = facts.amount_tolerance_paise
    checks = [
        _equals("UTR_MATCH", buyer.utr, seller.utr),
        _amounts_agree(buyer.amount_paise, seller.amount_paise, tolerance),
        _amount_vs_order(
            "BUYER_AMOUNT_EQUALS_ORDER", buyer.amount_paise, facts.order_amount_paise, tolerance
        ),
        _amount_vs_order(
            "SELLER_AMOUNT_EQUALS_ORDER", seller.amount_paise, facts.order_amount_paise, tolerance
        ),
        _ocr_check(buyer, facts.ocr_min_confidence, tolerance),
        _ocr_check(seller, facts.ocr_min_confidence, tolerance),
        _utr_on_screenshot(facts),
        Check("ROUTE_MATCHES_INSTRUCTION", "PASS")
        if buyer.route == seller.route == facts.instruction_route
        else Check("ROUTE_MATCHES_INSTRUCTION", "FAIL", "ROUTE_MISMATCH"),
        Check("UTR_UNIQUE", "FAIL", "UTR_REUSED")
        if facts.utr_used_elsewhere
        else Check("UTR_UNIQUE", "PASS"),
        Check("EVIDENCE_NOT_REUSED", "FAIL", "EVIDENCE_REUSED")
        if facts.buyer_file_reused or facts.seller_file_reused
        else Check("EVIDENCE_NOT_REUSED", "PASS"),
        Check("EVIDENCE_NOT_IDENTICAL", "FAIL", "IDENTICAL_EVIDENCE")
        if facts.identical_evidence
        else Check("EVIDENCE_NOT_IDENTICAL", "PASS"),
        *(_signal_check(label, codes, facts.signals) for label, codes in SIGNAL_GROUPS.items()),
        Check("ACCOUNTS_IN_GOOD_STANDING", "PASS")
        if facts.accounts_in_good_standing
        else Check("ACCOUNTS_IN_GOOD_STANDING", "FAIL", "ACCOUNT_RESTRICTED"),
        Check("SELLER_EVIDENCE_ON_TIME", "PASS")
        if facts.seller_evidence_on_time
        else Check("SELLER_EVIDENCE_ON_TIME", "FAIL", "SELLER_EVIDENCE_LATE"),
        Check("NO_NOT_RECEIVED_STATEMENT", "FAIL", "SELLER_REPORTED_NOT_RECEIVED")
        if facts.not_received_statement
        else Check("NO_NOT_RECEIVED_STATEMENT", "PASS"),
        _other_blocking(facts.signals),
        _integrity_check(facts),
        _status_check(facts),
        _payee_check(facts),
        _date_check(facts),
        _payer_check(facts),
    ]
    if any(check.outcome == "FAIL" for check in checks):
        result: MatchResultCode = "MISMATCHED"
    elif any(check.outcome == "INCONCLUSIVE" for check in checks):
        result = "INCONCLUSIVE"
    else:
        result = "MATCHED"
    return MatchResult(result, tuple(checks))


AMOUNT_VS_ORDER: Final = frozenset({"BUYER_AMOUNT_EQUALS_ORDER", "SELLER_AMOUNT_EQUALS_ORDER"})


def amount_only_mismatch(result: MatchResult) -> bool:
    """True when the one problem is that the agreed paid amount differs from the order amount:
    ``UTR_MATCH`` and ``AMOUNTS_MATCH`` pass, both amount-versus-order controls fail, and every
    other control passes (owner, D-078)."""
    if result.result != "MISMATCHED":
        return False
    by_code = {check.code: check for check in result.checks}
    if any(
        by_code.get(code) is None or by_code[code].outcome != "FAIL" for code in AMOUNT_VS_ORDER
    ):
        return False
    return (
        all(
            check.outcome in _PASSING
            for check in result.checks
            if check.code not in AMOUNT_VS_ORDER
        )
        and {"UTR_MATCH", "AMOUNTS_MATCH"} <= by_code.keys()
    )
