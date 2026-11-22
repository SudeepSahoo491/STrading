"""The D-060 matcher: every control, the result codes, and "never proof" (pure)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from strading.payments.matching import (
    IntegrityFacts,
    MatchFacts,
    OcrFacts,
    SideEvidence,
    SignalFact,
    match,
)

UTR = "412345678901"
AMOUNT = 212_900


def _ocr(**overrides: object) -> OcrFacts:
    values: dict[str, object] = {
        "status": "READ",
        "utr": UTR,
        "utr_confidence": 90,
        "amount_paise": AMOUNT,
        "amount_confidence": 90,
        "route": "UPI",
        "route_confidence": 85,
    }
    values.update(overrides)
    return OcrFacts(**values)  # type: ignore[arg-type]


def _side(role: str, **overrides: object) -> SideEvidence:
    values: dict[str, object] = {
        "role": role,
        "utr": UTR,
        "amount_paise": AMOUNT,
        "route": "UPI",
        "ocr": _ocr(),
        "integrity": IntegrityFacts("CLEAN", 0),
    }
    values.update(overrides)
    return SideEvidence(**values)  # type: ignore[arg-type]


def facts(**overrides: object) -> MatchFacts:
    values: dict[str, object] = {
        "order_amount_paise": AMOUNT,
        "instruction_route": "UPI",
        "buyer": _side("BUYER"),
        "seller": _side("SELLER"),
        "utr_used_elsewhere": False,
        "buyer_file_reused": False,
        "seller_file_reused": False,
        "identical_evidence": False,
        "signals": [],
        "accounts_in_good_standing": True,
        "seller_evidence_on_time": True,
        "not_received_statement": False,
        "ocr_min_confidence": 60,
        "integrity_block_score": 40,
        "integrity_review_score": 20,
    }
    values.update(overrides)
    return MatchFacts(**values)  # type: ignore[arg-type]


def outcome(result_facts: MatchFacts, code: str) -> tuple[str, str | None]:
    check = next(c for c in match(result_facts).checks if c.code == code)
    return check.outcome, check.reason


def test_everything_consistent_matches() -> None:
    result = match(facts())
    assert result.result == "MATCHED"
    assert all(check.outcome == "PASS" for check in result.checks)
    assert result.review_reasons == []
    # The 16 D-060 controls (OCR and signals split per side/kind), the four screenshot-field
    # checks of D-080 item 4 (status, payee, date, payer) and D-151's SCREENSHOT_SHOWS_UTR.
    assert len(result.checks) == 23


def test_a_utr_mismatch_is_a_mismatch() -> None:
    result = match(facts(seller=_side("SELLER", utr="499999999999", ocr=_ocr(utr="499999999999"))))
    assert result.result == "MISMATCHED"
    assert "UTR_MATCH_FAILED" in result.review_reasons


@pytest.mark.parametrize("over", [1, 99, 100, 200_000])
def test_an_overpayment_is_never_a_success(over: int) -> None:
    paid = AMOUNT + over
    result = match(
        facts(
            amount_tolerance_paise=99,
            buyer=_side("BUYER", amount_paise=paid, ocr=_ocr(amount_paise=paid)),
            seller=_side("SELLER", amount_paise=paid, ocr=_ocr(amount_paise=paid)),
        )
    )
    assert result.result == "MISMATCHED"
    assert "OVERPAYMENT" in result.review_reasons


@pytest.mark.parametrize("over", [1, 99, 100, 200_000])
def test_a_screenshot_above_the_order_is_never_a_success(over: int) -> None:
    high = _ocr(amount_paise=AMOUNT + over)
    result = match(
        facts(
            amount_tolerance_paise=99,
            buyer=_side("BUYER", ocr=high),
            seller=_side("SELLER", ocr=high),
        )
    )
    assert result.result != "MATCHED"


def test_amounts_must_match_each_other_and_the_order() -> None:
    both_low = facts(
        buyer=_side("BUYER", amount_paise=100_000, ocr=_ocr(amount_paise=100_000)),
        seller=_side("SELLER", amount_paise=100_000, ocr=_ocr(amount_paise=100_000)),
    )
    result = match(both_low)
    assert result.result == "MISMATCHED"
    assert "UNDERPAYMENT" in result.review_reasons  # never completes automatically
    both_high = facts(
        buyer=_side("BUYER", amount_paise=300_000, ocr=_ocr(amount_paise=300_000)),
        seller=_side("SELLER", amount_paise=300_000, ocr=_ocr(amount_paise=300_000)),
    )
    assert "OVERPAYMENT" in match(both_high).review_reasons  # staff establish the amount
    differing = facts(seller=_side("SELLER", amount_paise=212_800, ocr=_ocr(amount_paise=212_800)))
    assert outcome(differing, "AMOUNTS_MATCH")[0] == "FAIL"


@pytest.mark.parametrize(
    ("ocr", "expected", "reason"),
    [
        # D-151: one screenshot's gaps and the buyer's screenshot amount are NOTEs (the other
        # screenshot still shows the UTR); a contradicting screenshot UTR is a FAIL.
        (None, "NOTE", "OCR_UNREADABLE"),
        (_ocr(status="UNREADABLE", utr=None, amount_paise=None), "NOTE", "OCR_UNREADABLE"),
        (_ocr(status="FAILED"), "NOTE", "OCR_UNREADABLE"),
        (_ocr(utr=None, utr_confidence=None), "NOTE", "OCR_UTR_UNREADABLE"),
        (_ocr(utr_confidence=30), "NOTE", "OCR_UTR_UNREADABLE"),
        (_ocr(amount_confidence=10), "NOTE", "OCR_AMOUNT_UNREADABLE"),
        (_ocr(utr="412345678999"), "FAIL", "OCR_UTR_MISMATCH"),
        (_ocr(amount_paise=212_000), "NOTE", "OCR_AMOUNT_MISMATCH"),
        (_ocr(route="BANK"), "NOTE", "OCR_ROUTE_MISMATCH"),
        (_ocr(route="BANK", route_confidence=20), "PASS", None),  # not confident: not compared
        (_ocr(route=None, route_confidence=None), "PASS", None),
    ],
)
def test_ocr_consistency(ocr: OcrFacts | None, expected: str, reason: str | None) -> None:
    result_facts = facts(buyer=_side("BUYER", ocr=ocr))
    assert outcome(result_facts, "OCR_CONSISTENT_BUYER") == (expected, reason)
    assert (match(result_facts).result == "MATCHED") == (expected in {"PASS", "NOTE"})


def test_a_qr_payment_reads_as_upi() -> None:
    qr = facts(
        instruction_route="QR",
        buyer=_side("BUYER", route="QR"),
        seller=_side("SELLER", route="QR"),
    )
    assert match(qr).result == "MATCHED"


def test_the_route_must_match_the_frozen_instruction() -> None:
    result = match(facts(instruction_route="BANK"))
    assert outcome(facts(instruction_route="BANK"), "ROUTE_MATCHES_INSTRUCTION")[0] == "FAIL"
    assert result.result == "MISMATCHED"


@pytest.mark.parametrize(
    ("override", "code", "reason"),
    [
        ({"utr_used_elsewhere": True}, "UTR_UNIQUE", "UTR_REUSED"),
        ({"buyer_file_reused": True}, "EVIDENCE_NOT_REUSED", "EVIDENCE_REUSED"),
        ({"seller_file_reused": True}, "EVIDENCE_NOT_REUSED", "EVIDENCE_REUSED"),
        ({"identical_evidence": True}, "EVIDENCE_NOT_IDENTICAL", "IDENTICAL_EVIDENCE"),
        ({"accounts_in_good_standing": False}, "ACCOUNTS_IN_GOOD_STANDING", "ACCOUNT_RESTRICTED"),
        ({"seller_evidence_on_time": False}, "SELLER_EVIDENCE_ON_TIME", "SELLER_EVIDENCE_LATE"),
        (
            {"not_received_statement": True},
            "NO_NOT_RECEIVED_STATEMENT",
            "SELLER_REPORTED_NOT_RECEIVED",
        ),
    ],
)
def test_each_control_blocks_automatic_completion(
    override: dict[str, object], code: str, reason: str
) -> None:
    result_facts = facts(**override)
    assert outcome(result_facts, code) == ("FAIL", reason)
    assert match(result_facts).result == "MISMATCHED"


@pytest.mark.parametrize(
    ("signal", "code"),
    [
        ("SELF_TRADE", "NO_SELF_TRADE"),
        ("SELF_TRADE_REPURCHASE", "NO_SELF_TRADE"),
        ("SHARED_DEVICE", "NO_RELATED_ACCOUNT"),
        ("SHARED_PAYOUT_DESTINATION", "NO_RELATED_ACCOUNT"),
        ("RECIPROCAL_TRADE", "NO_CIRCULAR_TRADING"),
        ("CIRCULAR_TRADE", "NO_CIRCULAR_TRADING"),
        ("REPEATED_PAIR", "NO_BLOCKING_RISK_SIGNAL"),
        ("NEAR_DUPLICATE_UTR", "NO_BLOCKING_RISK_SIGNAL"),
    ],
)
def test_anti_collusion_signals_block(signal: str, code: str) -> None:
    result_facts = facts(signals=[SignalFact(signal, blocking=True)])
    assert outcome(result_facts, code) == ("FAIL", signal)
    assert match(result_facts).result == "MISMATCHED"


def test_a_non_blocking_signal_is_recorded_but_does_not_stop_completion() -> None:
    # Signal -> flag -> investigation: a low signal alone never stops or punishes (§40).
    result_facts = facts(signals=[SignalFact("SHARED_NETWORK", blocking=False)])
    assert match(result_facts).result == "MATCHED"


@pytest.mark.parametrize(
    ("integrity", "expected"),
    [
        (IntegrityFacts("CLEAN", 0), "PASS"),
        (IntegrityFacts("CLEAN", 25), "INCONCLUSIVE"),
        (IntegrityFacts("INCONCLUSIVE", 0), "INCONCLUSIVE"),
        (IntegrityFacts("FAILED", 0), "INCONCLUSIVE"),
        (None, "INCONCLUSIVE"),
        (IntegrityFacts("SUSPICIOUS", 40), "FAIL"),
        (IntegrityFacts("CLEAN", 45), "FAIL"),
    ],
)
def test_integrity_signals(integrity: IntegrityFacts | None, expected: str) -> None:
    result_facts = facts(seller=_side("SELLER", integrity=integrity))
    assert outcome(result_facts, "INTEGRITY_CLEAN")[0] == expected
    assert (match(result_facts).result == "MATCHED") is (expected == "PASS")


def test_a_fail_outranks_an_inconclusive() -> None:
    unread = {"buyer": _side("BUYER", ocr=None), "seller": _side("SELLER", ocr=None)}
    result_facts = facts(utr_used_elsewhere=True, **unread)
    assert match(result_facts).result == "MISMATCHED"
    # D-151: no screenshot shows the UTR at all: uncertain, never completed.
    assert match(facts(**unread)).result == "INCONCLUSIVE"
    assert outcome(facts(**unread), "SCREENSHOT_SHOWS_UTR") == (
        "INCONCLUSIVE",
        "OCR_UTR_UNREADABLE",
    )


# ---- D-151 (owner, 2026-11-23): UTR, amount, date and time first -------------------------------
def test_one_readable_screenshot_with_the_utr_is_enough() -> None:
    result = match(facts(seller=_side("SELLER", ocr=None, amount_paise=None)))
    assert result.result == "MATCHED"
    assert "OCR_UNREADABLE" in result.notes
    assert "SELLER_AMOUNT_UNREADABLE" in result.notes
    assert result.review_reasons == []


def test_the_buyers_screenshot_amount_never_blocks_the_typed_amount() -> None:
    misread = _side("BUYER", ocr=_ocr(amount_paise=AMOUNT * 100))  # e.g. "111.00" read as 11100
    result = match(facts(buyer=misread))
    assert result.result == "MATCHED"
    assert result.notes == ["OCR_AMOUNT_MISMATCH"]


@pytest.mark.parametrize("seller_reads", [AMOUNT - 10_000, AMOUNT + 10_000])
def test_the_sellers_screenshot_amount_still_protects_the_seller(seller_reads: int) -> None:
    # The buyer typed the full price, but the seller's own screenshot shows another amount.
    result = match(
        facts(
            seller=_side("SELLER", amount_paise=seller_reads, ocr=_ocr(amount_paise=seller_reads))
        )
    )
    assert result.result == "MISMATCHED"
    assert "SELLER_AMOUNT_EQUALS_ORDER" in {c.code for c in result.checks if c.outcome == "FAIL"}


def test_a_typed_amount_below_the_order_still_never_completes() -> None:
    low = AMOUNT - 100_000
    result = match(facts(buyer=_side("BUYER", amount_paise=low, ocr=_ocr(amount_paise=low))))
    assert result.result == "MISMATCHED"


def test_a_reciprocal_trade_is_recorded_but_never_blocks() -> None:
    result = match(facts(signals=[SignalFact("RECIPROCAL_TRADE", blocking=False)]))
    assert result.result == "MATCHED"
    assert outcome(
        facts(signals=[SignalFact("RECIPROCAL_TRADE", blocking=False)]), "NO_CIRCULAR_TRADING"
    ) == ("NOTE", "RECIPROCAL_TRADE")
    assert match(facts(signals=[SignalFact("REPEATED_PAIR", blocking=False)])).result == "MATCHED"
    circular = facts(signals=[SignalFact("CIRCULAR_TRADE", blocking=True)])
    assert match(circular).result == "MISMATCHED"  # A -> B -> C -> A still blocks


def test_the_ocr_date_is_never_compared() -> None:
    # D-058 removed the timestamp check: nothing in the facts carries a date.
    assert "datetime" not in " ".join(field for field in MatchFacts.__dataclass_fields__)
    assert match(replace(facts())).result == "MATCHED"
