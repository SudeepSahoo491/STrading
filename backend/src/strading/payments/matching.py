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

The transaction date/time read by OCR is never compared: the owner removed that check (D-058).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

Outcome = Literal["PASS", "FAIL", "INCONCLUSIVE"]
MatchResultCode = Literal["MATCHED", "MISMATCHED", "INCONCLUSIVE"]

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


@dataclass(frozen=True, slots=True)
class IntegrityFacts:
    status: str  # CLEAN, SUSPICIOUS, INCONCLUSIVE, FAILED
    risk_score: int


@dataclass(frozen=True, slots=True)
class SideEvidence:
    role: Literal["BUYER", "SELLER"]
    utr: str
    amount_paise: int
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
        return [check.reason or check.code for check in self.checks if check.outcome != "PASS"]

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


def _amount_vs_order(label: str, amount: int, order_amount: int) -> Check:
    if amount == order_amount:
        return Check(label, "PASS")
    reason = "UNDERPAYMENT" if amount < order_amount else "OVERPAYMENT"
    return Check(label, "FAIL", reason)


def _ocr_check(side: SideEvidence, minimum: int) -> Check:  # noqa: PLR0911 - ordered checks
    label = f"OCR_CONSISTENT_{side.role}"
    ocr = side.ocr
    if ocr is None or ocr.status in {"UNREADABLE", "FAILED"}:
        return Check(label, "INCONCLUSIVE", "OCR_UNREADABLE")
    confident_utr = ocr.utr is not None and (ocr.utr_confidence or 0) >= minimum
    confident_amount = ocr.amount_paise is not None and (ocr.amount_confidence or 0) >= minimum
    # A confidently read value that contradicts the typed one is a contradiction (FAIL).
    if confident_utr and ocr.utr != side.utr:
        return Check(label, "FAIL", "OCR_UTR_MISMATCH")
    if confident_amount and ocr.amount_paise != side.amount_paise:
        return Check(label, "FAIL", "OCR_AMOUNT_MISMATCH")
    confident_route = ocr.route is not None and (ocr.route_confidence or 0) >= minimum
    if confident_route and _family(ocr.route) != _family(side.route):
        return Check(label, "FAIL", "OCR_ROUTE_MISMATCH")
    # The UTR and the amount are required fields: both must be read confidently (D-060).
    if not confident_utr:
        return Check(label, "INCONCLUSIVE", "OCR_UTR_UNREADABLE")
    if not confident_amount:
        return Check(label, "INCONCLUSIVE", "OCR_AMOUNT_UNREADABLE")
    return Check(label, "PASS")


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
    hits = sorted({s.code for s in signals if s.code in codes})
    if hits:
        return Check(label, "FAIL", hits[0])
    return Check(label, "PASS")


def _other_blocking(signals: Sequence[SignalFact]) -> Check:
    grouped = set().union(*SIGNAL_GROUPS.values())
    hits = sorted({s.code for s in signals if s.blocking and s.code not in grouped})
    if hits:
        return Check("NO_BLOCKING_RISK_SIGNAL", "FAIL", hits[0])
    return Check("NO_BLOCKING_RISK_SIGNAL", "PASS")


def match(facts: MatchFacts) -> MatchResult:
    """Run every D-060 control. Pure and deterministic."""
    buyer, seller = facts.buyer, facts.seller
    checks = [
        _equals("UTR_MATCH", buyer.utr, seller.utr),
        _equals("AMOUNTS_MATCH", buyer.amount_paise, seller.amount_paise),
        _amount_vs_order("BUYER_AMOUNT_EQUALS_ORDER", buyer.amount_paise, facts.order_amount_paise),
        _amount_vs_order(
            "SELLER_AMOUNT_EQUALS_ORDER", seller.amount_paise, facts.order_amount_paise
        ),
        _ocr_check(buyer, facts.ocr_min_confidence),
        _ocr_check(seller, facts.ocr_min_confidence),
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
    ]
    if any(check.outcome == "FAIL" for check in checks):
        result: MatchResultCode = "MISMATCHED"
    elif any(check.outcome == "INCONCLUSIVE" for check in checks):
        result = "INCONCLUSIVE"
    else:
        result = "MATCHED"
    return MatchResult(result, tuple(checks))
