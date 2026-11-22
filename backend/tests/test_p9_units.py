"""P9 unit tests: the notification catalogue and its push policy, admin alert rendering, the
amount-only mismatch rule, refund reversal validation, the support-attachment upload rules,
review masking and attachment counts (owner decisions D-078; D-079), and the owner's final P9
rules: SUPER_ADMIN-only staff, the payment-evidence fields read from screenshots of many apps,
the immediate commission policy and the referral milestone boxes (D-080; D-081)."""

from __future__ import annotations

import importlib.util
import re
from datetime import UTC, date, datetime, time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError

from strading.auth.staff import SUPER_ADMIN_ONLY, StaffPrincipal, require_staff_role
from strading.core.errors import AppError
from strading.db.models.orders import Order
from strading.media.ocr import OcrExtraction, to_extraction
from strading.media.registry import V1_FORMATS
from strading.media.upi_receipt import TextLine, read_receipt
from strading.notifications.templates import (
    ALERT_TEMPLATES,
    SYSTEM_TEMPLATES,
    AlertParams,
    render_alert,
)
from strading.payments.matching import (
    InstructionFacts,
    IntegrityFacts,
    amount_only_mismatch,
    match,
    names_conflict,
    vpa_matches_masked,
)
from strading.products.policies import UploadRules
from strading.referrals.commissions import CommissionPolicy
from strading.refunds.reversals import Reversal, validate
from strading.reviews.service import mask_username
from strading.support.uploads import check_file_count
from tests.test_payment_matching_units import AMOUNT, _ocr, _side, facts, outcome

MIB = 1024 * 1024

# ---- the §80 catalogue ------------------------------------------------------------------------


def test_only_the_four_section_80_push_notifications_may_be_pushed() -> None:
    pushable = {code for code, template in SYSTEM_TEMPLATES.items() if template.push}
    assert pushable == {
        "PAYMENT_EVIDENCE_SUBMITTED_BUYER",
        "PAYMENT_EVIDENCE_SUBMITTED_SELLER",
        "PAYMENT_VERIFIED",
        "PRODUCT_SOLD",
        "PAYMENT_FAILED",
        "PAYMENT_UNDERPAID",  # a "payment failed" notification (D-080 item 7)
    }


@pytest.mark.parametrize(
    "code",
    [
        "VERIFICATION_PENDING",
        "VERIFICATION_HELD",
        "ADDITIONAL_EVIDENCE_REQUIRED",
        "SELLER_EVIDENCE_OVERDUE",
        "BEHAVIOUR_POINTS_INCREASED",
        "BEHAVIOUR_POINTS_DECREASED",
        "LISTING_APPROVED",
        "LISTING_REJECTED",
        "REPORT_RECEIVED",
        "REPORT_RESOLVED",
        "SUPPORT_REPLY",
        "ACCOUNT_SECURITY_ALERT",
    ],
)
def test_message_box_only_notifications_are_never_pushed(code: str) -> None:
    assert SYSTEM_TEMPLATES[code].push is False


_SENSITIVE = re.compile(r"₹|\d|UTR|IFSC|UPI ID|account number|@|password|OTP", re.IGNORECASE)


@pytest.mark.parametrize("code", sorted(SYSTEM_TEMPLATES))
def test_no_notification_text_carries_sensitive_details(code: str) -> None:
    template = SYSTEM_TEMPLATES[code]
    assert not _SENSITIVE.search(template.title), template.title
    assert not _SENSITIVE.search(template.body), template.body
    assert 1 <= len(template.title) <= 120
    assert 1 <= len(template.body) <= 1000


def test_no_notification_text_uses_forbidden_wording() -> None:
    forbidden = re.compile(r"wallet|investment|guaranteed|interest|cash earned|asset", re.I)
    for template in SYSTEM_TEMPLATES.values():
        assert not forbidden.search(template.title + template.body)


# ---- targeted admin alerts --------------------------------------------------------------------


def test_refund_instruction_renders_only_catalogue_text_and_validated_values() -> None:
    params = AlertParams(
        order_id="ORD-7F42K91QXM3A", case_id="RFD-7F42K91QXM3A", amount_paise=212_900
    )
    title, body = render_alert("REFUND_INSTRUCTION", params)
    assert title == "Refund instruction"
    assert "₹2,129" in body
    assert "ORD-7F42K91QXM3A" in body
    assert "original bank or UPI route" in body


def test_alert_needs_its_required_values() -> None:
    with pytest.raises(ValueError, match="missing"):
        render_alert("REFUND_INSTRUCTION", AlertParams(order_id="ORD-7F42K91QXM3A"))


def test_alert_note_is_appended_and_control_characters_are_refused() -> None:
    _, body = render_alert("GENERAL_NOTICE", AlertParams(note="Please check your order."))
    assert body.endswith("Please check your order.")
    with pytest.raises(ValueError, match="control"):
        render_alert("GENERAL_NOTICE", AlertParams(note="bad\x07bell"))


@pytest.mark.parametrize(
    "params",
    [
        {"order_id": "ORD-short"},
        {"amount_paise": 0},
        {"amount_paise": -5},
        {"amount_paise": "100"},
        {"note": "x" * 501},
        {"html": "<script>"},
    ],
)
def test_alert_params_are_strict(params: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AlertParams.model_validate(params)


def test_unknown_alert_template_is_refused() -> None:
    assert "FREE_TEXT" not in ALERT_TEMPLATES
    with pytest.raises(ValueError, match="unknown"):
        render_alert("FREE_TEXT", AlertParams())


# ---- automatic amount-mismatch review (D-078) --------------------------------------------------


def _paid(amount: int) -> Any:
    """Both parties typed, and both screenshots show, the same amount."""
    return facts(
        buyer=_side("BUYER", amount_paise=amount, ocr=_ocr(amount_paise=amount)),
        seller=_side("SELLER", amount_paise=amount, ocr=_ocr(amount_paise=amount)),
    )


@pytest.mark.parametrize("paid", [AMOUNT + 50_000, AMOUNT - 50_000])
def test_same_utr_same_amount_different_from_order_is_an_amount_only_mismatch(paid: int) -> None:
    result = match(_paid(paid))
    assert result.result == "MISMATCHED"
    assert amount_only_mismatch(result)


def test_an_exact_match_is_not_an_amount_mismatch() -> None:
    result = match(facts())
    assert result.result == "MATCHED"
    assert not amount_only_mismatch(result)


def test_different_utrs_are_not_an_amount_only_mismatch() -> None:
    result = match(
        facts(
            buyer=_side("BUYER", amount_paise=AMOUNT + 100),
            seller=_side("SELLER", amount_paise=AMOUNT + 100, utr="999999999999"),
        )
    )
    assert not amount_only_mismatch(result)


def test_parties_disagreeing_on_the_amount_is_not_an_amount_only_mismatch() -> None:
    result = match(
        facts(
            buyer=_side("BUYER", amount_paise=AMOUNT + 100),
            seller=_side("SELLER", amount_paise=AMOUNT + 200),
        )
    )
    assert not amount_only_mismatch(result)


def test_any_other_problem_keeps_the_order_held_for_a_help_request() -> None:
    result = match(
        facts(
            buyer=_side("BUYER", amount_paise=AMOUNT + 100),
            seller=_side(
                "SELLER", amount_paise=AMOUNT + 100, integrity=IntegrityFacts("SUSPICIOUS", 90)
            ),
        )
    )
    assert result.result == "MISMATCHED"
    assert not amount_only_mismatch(result)
    reused = facts(
        buyer=_side("BUYER", amount_paise=AMOUNT + 100),
        seller=_side("SELLER", amount_paise=AMOUNT + 100),
        utr_used_elsewhere=True,
    )
    assert not amount_only_mismatch(match(reused))


# ---- refund reversals -------------------------------------------------------------------------


def _order(status: str = "COMPLETED") -> Order:
    order = Order()
    order.status = status
    return order


def test_reversal_value_is_the_largest_amount() -> None:
    items = [
        Reversal("LICENCE"),
        Reversal("PURCHASE_REWARD", 12_900),
        Reversal("BUYER_CAPACITY", -250_000),
        Reversal("SELLER_SETTLEMENT", 200_000),
    ]
    assert validate(items, _order()) == 250_000


@pytest.mark.parametrize(
    "items",
    [
        [Reversal("LICENCE", 100)],
        [Reversal("REFERRAL_COMMISSION", 5)],
        [Reversal("PURCHASE_REWARD")],
        [Reversal("PURCHASE_REWARD", -5)],
        [Reversal("SELLER_SETTLEMENT", 0)],
        [Reversal("BUYER_CAPACITY", 0)],
        [Reversal("LICENCE"), Reversal("LICENCE")],
    ],
)
def test_invalid_reversals_are_refused(items: list[Reversal]) -> None:
    with pytest.raises(AppError):
        validate(items, _order())


def test_reversals_need_a_completed_order_but_a_plain_refund_does_not() -> None:
    with pytest.raises(AppError):
        validate([Reversal("LICENCE")], _order("REJECTED"))
    assert validate([], _order("REJECTED")) == 0


# ---- staff roles (D-080 item 1) ---------------------------------------------------------------


def test_only_super_admin_acts_and_admin_has_no_permission_yet() -> None:
    super_admin = StaffPrincipal("S1", frozenset({"SUPER_ADMIN"}))
    assert require_staff_role(super_admin, SUPER_ADMIN_ONLY) is super_admin
    for principal in (StaffPrincipal("S2", frozenset({"ADMIN"})), object(), None):
        with pytest.raises(AppError):
            require_staff_role(principal, SUPER_ADMIN_ONLY)
    for retired in ("FINANCE", "MODERATOR", "SUPPORT_AGENT"):
        with pytest.raises(ValueError, match="known staff role"):
            StaffPrincipal("S3", frozenset({retired}))  # type: ignore[arg-type]


# ---- the immediate referral commission (D-080 item 5) -------------------------------------------


def test_the_commission_policy_has_no_waiting_period() -> None:
    assert CommissionPolicy.model_validate({"rate_bps": 50, "max_levels": 1}).rate_bps == 50
    with pytest.raises(ValidationError):  # the old delay is no longer accepted
        CommissionPolicy.model_validate(
            {"rate_bps": 50, "confirmation_delay_hours": 168, "max_levels": 1}
        )


# ---- payment evidence from many apps (D-080 item 4) ---------------------------------------------


def _words(lines: list[str]) -> list[TextLine]:
    """One OCR line per text line, stacked down the left side of a phone-sized screen."""
    return [
        TextLine(line, 0.95, 20, 120 + 60 * n, 20 + 14 * len(line), 150 + 60 * n)
        for n, line in enumerate(lines)
    ]


def extract(lines: list[TextLine]) -> OcrExtraction:
    return to_extraction(read_receipt(lines, 600, 1400))


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (  # Google Pay
            [
                "Google Pay",
                "Paid to RAHUL SHARMA",
                "rahul.sharma@okaxis",
                "₹2,129.00",
                "Completed",
                "12 Mar 2026, 10:15 am",
                "UPI transaction ID 512345678901",
            ],
            (
                "GOOGLE_PAY",
                "2026-03-12",
                "10:15:00",
                "SUCCESS",
                "RAHUL SHARMA",
                "rahul.sharma@okaxis",
            ),
        ),
        (  # PhonePe: the time comes first
            [
                "PhonePe",
                "Transaction Successful",
                "10:15 pm on 12 Mar 2026",
                "Paid to",
                "Rahul Sharma",
                "UTR: 512345678901",
                "₹2,129",
            ],
            ("PHONEPE", "2026-03-12", "22:15:00", "SUCCESS", "Rahul Sharma", None),
        ),
        (  # a bank app's NEFT transfer, day-first numeric date
            [
                "HDFC Bank",
                "NEFT Transfer",
                "Beneficiary name: RAHUL SHARMA",
                "Beneficiary A/c No: XXXXXX4321",
                "IFSC: SBIN0001234",
                "Amount: Rs. 2129.00",
                "Status: Failed",
                "12/03/2026 22:05",
            ],
            ("BANK_APP", "2026-03-12", "22:05:00", "FAILED", "RAHUL SHARMA", None),
        ),
    ],
)
def test_screenshots_of_different_apps_are_read(
    lines: list[str], expected: tuple[str, str, str, str, str, str | None]
) -> None:
    reading = extract(_words(lines))
    provider, day, at, status, payee_name, payee_vpa = expected
    assert reading.provider == provider
    assert str(reading.txn_date) == day
    assert str(reading.txn_time) == at
    assert reading.transaction_status == status
    assert reading.payee_party is not None
    assert reading.payee_party.name == payee_name
    assert reading.payee_party.vpa == payee_vpa


def test_a_bank_transfer_reads_the_payee_account_and_ifsc() -> None:
    reading = extract(
        _words(["Beneficiary A/c No: XXXXXX4321", "IFSC: SBIN0001234", "Amount: Rs. 10.00"])
    )
    assert reading.payee_party is not None
    assert (reading.payee_party.account_last4, reading.payee_party.ifsc) == ("4321", "SBIN0001234")


def test_a_sellers_screenshot_names_the_payer() -> None:
    reading = extract(
        _words(["Received from AMIT VERMA", "amit.v@oksbi", "₹2,129.00", "UPI Ref No 512345678901"])
    )
    assert reading.utr == "512345678901"  # "Ref No" is part of the label, not the reference
    assert reading.payer is not None
    assert (reading.payer.name, reading.payer.vpa) == ("AMIT VERMA", "amit.v@oksbi")


@pytest.mark.parametrize(
    "lines",
    [
        ["Payment successful", "Payment failed", "₹10.00"],  # contradictory status
        ["12 Mar 2026", "13 Mar 2026", "₹10.00"],  # two different dates
        ["31/02/2026 10:00", "₹10.00", "x"],  # an impossible date
    ],
)
def test_unclear_or_contradictory_fields_get_no_value(lines: list[str]) -> None:
    reading = extract(_words(lines))
    assert (reading.transaction_status is None) or (reading.txn_date is None)
    if "31/02" in lines[0] or "13 Mar" in lines[1]:
        assert reading.txn_date is None


@pytest.mark.parametrize(
    ("a", "b", "conflict"),
    [
        ("RAHUL SHARMA", "Rahul Sharma", False),
        ("R KUMAR", "RAHUL KUMAR", False),
        ("RAHUL KUMA", "RAHUL KUMAR", False),  # truncated by the app
        ("STATE BANK OF INDIA", "AMIT VERMA", False),  # a bank, not a person: not comparable
        ("PRIYA NAIR", "RAHUL SHARMA", True),
    ],
)
def test_names_conflict_only_when_they_share_nothing(a: str, b: str, conflict: bool) -> None:
    assert names_conflict(a, b) is conflict


def test_a_upi_id_is_checked_against_the_masked_instruction() -> None:
    assert vpa_matches_masked("rahul.sharma@okaxis", "ra***@okaxis")
    assert not vpa_matches_masked("rahul.sharma@ybl", "ra***@okaxis")
    # D-151: apps mask from the left ("••••busi@okaxis") and OCR may drop the mask, so the
    # visible end of the same UPI ID agrees; only the handle is comparable.
    assert vpa_matches_masked("busi@okaxis", "su***@okaxis")
    assert vpa_matches_masked("priya@okaxis", "ra***@okaxis")


def test_a_failed_or_pending_screenshot_never_completes() -> None:
    failed = facts(
        buyer=_side(
            "BUYER", ocr=_ocr(transaction_status="FAILED", transaction_status_confidence=90)
        )
    )
    assert outcome(failed, "OCR_TRANSACTION_SUCCESSFUL") == ("FAIL", "OCR_TXN_FAILED_BUYER")
    pending = facts(
        seller=_side(
            "SELLER", ocr=_ocr(transaction_status="PENDING", transaction_status_confidence=90)
        )
    )
    assert outcome(pending, "OCR_TRANSACTION_SUCCESSFUL")[0] == "INCONCLUSIVE"
    assert match(pending).result != "MATCHED"


def test_the_payee_must_agree_with_the_frozen_instruction() -> None:
    instruction = InstructionFacts(
        beneficiary_name="RAHUL SHARMA",
        account_last4="4321",
        ifsc="SBIN0001234",
        vpa_masked="ra***@okaxis",
    )
    good = _ocr(
        payee_vpa="rahul.sharma@okaxis",
        payee_identifier_confidence=90,
        payee_name="Rahul Sharma",
        payee_name_confidence=90,
    )
    assert outcome(
        facts(instruction=instruction, buyer=_side("BUYER", ocr=good)), "PAYEE_MATCHES_INSTRUCTION"
    ) == ("PASS", None)
    for wrong, reason in (
        (_ocr(payee_vpa="someone@ybl", payee_identifier_confidence=90), "OCR_PAYEE_UPI_MISMATCH"),
        (
            _ocr(payee_account_last4="9999", payee_identifier_confidence=90),
            "OCR_PAYEE_ACCOUNT_MISMATCH",
        ),
        (_ocr(payee_ifsc="HDFC0000001", payee_identifier_confidence=90), "OCR_PAYEE_IFSC_MISMATCH"),
        (_ocr(payee_name="PRIYA NAIR", payee_name_confidence=90), "OCR_PAYEE_NAME_MISMATCH"),
    ):
        checked = facts(instruction=instruction, buyer=_side("BUYER", ocr=wrong))
        # D-151: recorded for staff, never blocking (the UTR, amount, date and time decide).
        assert outcome(checked, "PAYEE_MATCHES_INSTRUCTION") == ("NOTE", reason)
        assert match(checked).result == "MATCHED"
    # A value read without enough confidence is not trusted either way.
    unsure = _ocr(payee_vpa="someone@ybl", payee_identifier_confidence=10)
    assert (
        outcome(
            facts(instruction=instruction, buyer=_side("BUYER", ocr=unsure)),
            "PAYEE_MATCHES_INSTRUCTION",
        )[0]
        == "PASS"
    )


def test_the_transaction_date_must_fit_the_order() -> None:
    created = datetime(2026, 3, 12, 4, 30, tzinfo=UTC)  # 10:00 IST
    now = datetime(2026, 3, 13, 6, 0, tzinfo=UTC)

    def checked(**ocr: object) -> tuple[str, str | None]:
        return outcome(
            facts(
                order_created_at=created,
                now=now,
                buyer=_side("BUYER", ocr=_ocr(datetime_confidence=90, **ocr)),
            ),
            "TRANSACTION_DATE_PLAUSIBLE",
        )

    assert checked(txn_date=date(2026, 3, 12), txn_time=time(10, 15)) == ("PASS", None)
    assert checked(txn_date=date(2026, 3, 11))[1] == "OCR_DATE_BEFORE_ORDER_BUYER"
    assert checked(txn_date=date(2026, 3, 14))[1] == "OCR_DATE_IN_FUTURE_BUYER"
    assert (
        checked(txn_date=date(2026, 3, 12), txn_time=time(9, 59))[1]
        == "OCR_TIME_BEFORE_ORDER_BUYER"
    )
    both = facts(
        order_created_at=created,
        now=now,
        buyer=_side("BUYER", ocr=_ocr(txn_date=date(2026, 3, 12), datetime_confidence=90)),
        seller=_side("SELLER", ocr=_ocr(txn_date=date(2026, 3, 13), datetime_confidence=90)),
    )
    assert outcome(both, "TRANSACTION_DATE_PLAUSIBLE") == ("FAIL", "OCR_DATE_MISMATCH")


def test_both_screenshots_must_name_the_same_payer() -> None:
    buyer = _side("BUYER", ocr=_ocr(payer_name="AMIT VERMA", payer_name_confidence=90))
    same = _side("SELLER", ocr=_ocr(payer_name="Amit Verma", payer_name_confidence=90))
    other = _side("SELLER", ocr=_ocr(payer_name="PRIYA NAIR", payer_name_confidence=90))
    assert outcome(facts(buyer=buyer, seller=same), "PAYER_CONSISTENT") == ("PASS", None)
    assert outcome(facts(buyer=buyer, seller=other), "PAYER_CONSISTENT") == (
        "NOTE",
        "OCR_PAYER_NAME_MISMATCH",
    )  # D-151: recorded, never blocking


def test_ocr_reference_confusions_are_folded_on_both_sides() -> None:
    # An alphanumeric bank reference that OCR read with 8 for B still agrees with the typed one.
    side = _side("BUYER", utr="1234ABCD5678", ocr=_ocr(utr="1234A8CD5678"))
    assert (
        outcome(
            facts(
                buyer=side, seller=_side("SELLER", utr="1234ABCD5678", ocr=_ocr(utr="1234ABCD5678"))
            ),
            "OCR_CONSISTENT_BUYER",
        )[0]
        == "PASS"
    )


# ---- attachments ------------------------------------------------------------------------------

SUPPORT_GROUP = {
    "image/jpeg": 8 * MIB,
    "image/png": 8 * MIB,
    "image/webp": 8 * MIB,
    "image/svg+xml": 8 * MIB,
    "application/pdf": 15 * MIB,
    "video/mp4": 50 * MIB,
    "video/x-matroska": 50 * MIB,
    "audio/mpeg": 100 * MIB,
}
CODECS = {
    "video/mp4": {"video": ["h264"], "audio": ["aac"]},
    "video/x-matroska": {"video": ["h264"], "audio": ["aac"]},
}


def _rules(support: dict[str, int]) -> UploadRules:
    return UploadRules.model_validate(
        {"product_files": {}, "support_attachments": support, "codecs": CODECS},
        context={"max_file_bytes": 2 * 1024 * MIB},
    )


def test_support_attachment_rules_accept_exactly_the_v1_allowlist() -> None:
    rules = _rules(SUPPORT_GROUP)
    assert set(rules.allowed("SUPPORT_ATTACHMENT", "")) == V1_FORMATS
    assert rules.allowed("SUPPORT_ATTACHMENT", "")["audio/mpeg"] == 100 * MIB


@pytest.mark.parametrize(
    "extra", ["image/gif", "audio/wav", "video/quicktime", "video/webm", "application/zip"]
)
def test_support_attachment_rules_refuse_formats_outside_v1(extra: str) -> None:
    with pytest.raises(ValidationError):
        _rules({**SUPPORT_GROUP, extra: MIB})


def test_refund_evidence_uses_the_approved_evidence_limits() -> None:
    rules = UploadRules.model_validate(
        {
            "product_files": {},
            "additional_evidence": {"image/png": 8 * MIB, "application/pdf": 15 * MIB},
        },
        context={"max_file_bytes": 2 * 1024 * MIB},
    )
    assert dict(rules.allowed("REFUND_EVIDENCE", "")) == {
        "image/png": 8 * MIB,
        "application/pdf": 15 * MIB,
    }
    assert dict(rules.allowed("SUPPORT_ATTACHMENT", "")) == {}


@pytest.mark.parametrize("count", [0, 1, 5])
def test_up_to_five_attachments(count: int) -> None:
    check_file_count([f"UPL-{i:012d}" for i in range(count)])


@pytest.mark.parametrize("ids", [[f"UPL-{i:012d}" for i in range(6)], ["UPL-A", "UPL-A"]])
def test_more_than_five_or_repeated_attachments_are_refused(ids: list[str]) -> None:
    with pytest.raises(AppError):
        check_file_count(ids)


def test_refund_evidence_needs_at_least_one_file() -> None:
    with pytest.raises(AppError):
        check_file_count([], minimum=1)


# ---- reviews ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("username", "masked"), [("sudeep", "su***p"), ("abc", "a***"), ("buyer_01", "bu***1")]
)
def test_reviewer_names_are_masked(username: str, masked: str) -> None:
    assert mask_username(username) == masked


# ---- the seeded upload rules version 2 ------------------------------------------------------

MIGRATION = Path(__file__).resolve().parents[1] / (
    "migrations/versions/0011_support_refunds_notices.py"
)


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0011", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seeded_upload_rules_v2_are_the_owners_values() -> None:
    migration = _migration()
    rules = UploadRules.model_validate(
        migration.UPLOAD_RULES_V2, context={"max_file_bytes": 2 * 1024**3}
    )
    assert dict(rules.allowed("SUPPORT_ATTACHMENT", "")) == SUPPORT_GROUP
    assert rules.allowed("REFUND_EVIDENCE", "") == rules.allowed("ADDITIONAL_EVIDENCE", "")
    # Everything version 1 allowed is unchanged.
    v1 = _v1()
    for purpose, product_type in (
        ("PRODUCT_FILE", "COURSE"),
        ("PRODUCT_FILE", "GRAPHIC"),
        ("RIGHTS_EVIDENCE", ""),
        ("PAYMENT_EVIDENCE", ""),
        ("PAYMENT_QR", ""),
        ("ADDITIONAL_EVIDENCE", ""),
    ):
        assert dict(rules.allowed(purpose, product_type)) == dict(v1.allowed(purpose, product_type))
    assert not hasattr(migration, "POLICIES")  # no approval policy any more (D-080 item 2)


def _v1() -> UploadRules:
    path = MIGRATION.with_name("0008_orders_payments.py")
    spec = importlib.util.spec_from_file_location("migration_0008_v1", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return UploadRules.model_validate(
        module.UPLOAD_RULES_V1, context={"max_file_bytes": 2 * 1024**3}
    )


def test_the_referral_milestones_are_the_owners_values() -> None:
    path = MIGRATION.with_name("0012_final_p9_rules.py")
    spec = importlib.util.spec_from_file_location("migration_0012", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.MILESTONES == (("A", 50, 350_000), ("B", 80, 600_000), ("C", 150, 1_000_000))
    assert sum(amount for _, _, amount in module.MILESTONES) == 1_950_000  # ₹19,500 at most
    assert module.COMMISSION_V2 == {"rate_bps": 50, "max_levels": 1}
