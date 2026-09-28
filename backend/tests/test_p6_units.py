"""P6 pure units: timer schedule, payment-data vault, normalizers, UTRs, reward snapshots and
the payment upload-rule groups."""

from __future__ import annotations

import uuid

import pytest

from strading.core.errors import AppError, ErrorCode
from strading.orders.evidence import normalize_utr
from strading.orders.policies import (
    BehaviourRules,
    ManualPaymentPolicy,
    SellerTimeoutPolicy,
    _parse,
)
from strading.orders.rewards import RewardSnapshot
from strading.payments.fraud import edit_distance_at_most_one
from strading.payments.vault import (
    InvalidPaymentDetails,
    PaymentDataVault,
    build_vault,
    generate_key,
    mask_vpa,
    normalize_account_number,
    normalize_beneficiary,
    normalize_ifsc,
    normalize_vpa,
)
from strading.products.policies import parse_upload_rules

TIMEOUTS = {
    "freeze_after_hours": 12,
    "steps": [
        {"rule_code": "SELLER_EVIDENCE_12H", "at_hours": 12, "points_tenths": -20},
        {"rule_code": "SELLER_EVIDENCE_48H", "at_hours": 48, "points_tenths": -20},
    ],
    "repeat_rule_code": "SELLER_EVIDENCE_24H_STEP",
    "repeat_every_hours": 24,
    "repeat_points_tenths": -20,
}


def test_the_seller_timeout_schedule_is_the_pdf_one() -> None:
    policy = SellerTimeoutPolicy.model_validate(TIMEOUTS)
    assert policy.due_steps(11) == []
    assert policy.due_steps(12) == [("SELLER_EVIDENCE_12H", 1, 12, -20)]
    assert [s[2] for s in policy.due_steps(47)] == [12]
    assert [s[2] for s in policy.due_steps(48)] == [12, 48]
    assert [s[2] for s in policy.due_steps(71)] == [12, 48]
    assert policy.due_steps(72)[-1] == ("SELLER_EVIDENCE_24H_STEP", 1, 72, -20)
    assert [s[2] for s in policy.due_steps(120)] == [12, 48, 72, 96, 120]
    steps = policy.due_steps(120)
    assert [(s[0], s[1]) for s in steps[2:]] == [
        ("SELLER_EVIDENCE_24H_STEP", 1),
        ("SELLER_EVIDENCE_24H_STEP", 2),
        ("SELLER_EVIDENCE_24H_STEP", 3),
    ]


def test_policies_fail_closed_on_bad_values() -> None:
    assert _parse(ManualPaymentPolicy, {"order_lock_seconds": 1740, "currency": "INR"}) is not None
    assert _parse(ManualPaymentPolicy, {"order_lock_seconds": "1740", "currency": "INR"}) is None
    assert _parse(ManualPaymentPolicy, {"order_lock_seconds": 1740}) is None
    assert _parse(ManualPaymentPolicy, {"order_lock_seconds": 1740, "currency": "USD"}) is None
    assert _parse(ManualPaymentPolicy, None) is None
    assert (
        _parse(
            BehaviourRules,
            {
                "start_points_tenths": 100,
                "floor_points_tenths": 40,
                "extra": 1,
                "intervention_at_or_below_tenths": 40,
            },
        )
        is None
    )


def test_the_vault_encrypts_and_binds_to_the_field() -> None:
    vault = PaymentDataVault(encryption_key=bytes(range(32)), hmac_key=bytes(range(1, 33)))
    sealed = vault.seal("account_number", "123456789012")
    assert b"123456789012" not in sealed.ciphertext
    assert vault.reveal("account_number", sealed.ciphertext, sealed.key_version) == "123456789012"
    with pytest.raises(Exception):  # noqa: B017, PT011 - AES-GCM authentication failure
        vault.reveal("upi_vpa", sealed.ciphertext, sealed.key_version)
    # A copy of the ciphertext (the order's frozen instruction) still decrypts (§13).
    assert vault.reveal("account_number", bytes(sealed.ciphertext), 1) == "123456789012"
    assert vault.destination_hash("UPI|a@b") == vault.destination_hash("UPI|a@b")
    assert vault.destination_hash("UPI|a@b") != vault.destination_hash("UPI|a@c")


def test_the_vault_refuses_equal_or_missing_keys() -> None:
    with pytest.raises(ValueError, match="must differ"):
        PaymentDataVault(encryption_key=bytes(32), hmac_key=bytes(32))
    assert build_vault(None, None, generate_for_tests=False) is None
    assert build_vault("not-base64", generate_key(), generate_for_tests=False) is None
    assert build_vault(None, None, generate_for_tests=True) is not None
    assert build_vault(generate_key(), generate_key(), generate_for_tests=False) is not None


@pytest.mark.parametrize(
    ("func", "raw", "expected"),
    [
        (normalize_ifsc, " hdfc0001234 ", "HDFC0001234"),
        (normalize_account_number, "1234 5678-9012", "123456789012"),
        (normalize_vpa, " Rahul.Sharma@OkAxis ", "rahul.sharma@okaxis"),
        (normalize_beneficiary, "  Rahul   Sharma ", "Rahul Sharma"),
    ],
)
def test_normalizers(func: object, raw: str, expected: str) -> None:
    assert func(raw) == expected  # type: ignore[operator]


@pytest.mark.parametrize(
    ("func", "raw"),
    [
        (normalize_ifsc, "HDFC1001234"),  # 5th character must be 0
        (normalize_ifsc, "HDF00001234"),
        (normalize_account_number, "12345678"),  # too short
        (normalize_account_number, "12345ABC9012"),
        (normalize_vpa, "no-handle"),
        (normalize_vpa, "a@1bank"),
        (normalize_beneficiary, "123 Corp"),
    ],
)
def test_invalid_payment_details(func: object, raw: str) -> None:
    with pytest.raises(InvalidPaymentDetails):
        func(raw)  # type: ignore[operator]


def test_masks_never_show_the_full_value() -> None:
    assert mask_vpa("rahul.sharma@okaxis") == "ra***@okaxis"


def test_utr_normalization() -> None:
    assert normalize_utr(" 4123 4567-8901 ") == "412345678901"
    assert normalize_utr("hdfcr52024010112345678") == "HDFCR52024010112345678"
    for bad in ("12345", "UTR#123456", "₹123456789"):
        with pytest.raises(AppError) as info:
            normalize_utr(bad)
        assert info.value.code is ErrorCode.VALIDATION_ERROR


def test_near_duplicate_utr_distance() -> None:
    assert edit_distance_at_most_one("412345678901", "412345678902")
    assert edit_distance_at_most_one("412345678901", "41234567890")
    assert edit_distance_at_most_one("41234567890", "412345678901")
    assert not edit_distance_at_most_one("412345678901", "412345678901")
    assert not edit_distance_at_most_one("412345678901", "412345678999")
    assert not edit_distance_at_most_one("412345678901", "4123456789")


def test_reward_snapshot_rounds_down_and_round_trips() -> None:
    snapshot = RewardSnapshot(
        policy_version=1,
        rate_bps=620,
        fixed_paise=500,
        seller_bonus_paise=500,
        rounding="DOWN_PAISE",
        override_id=None,
    )
    assert snapshot.purchase_reward(212_900) == 13_699  # ₹136.99 (D-053)
    assert snapshot.purchase_reward(200_000) == 12_900  # ₹129.00
    override = uuid.uuid4()
    again = RewardSnapshot.from_json({**snapshot.as_json(), "override_id": str(override)})
    assert again.override_id == override
    assert RewardSnapshot.from_json(snapshot.as_json()) == snapshot


MB = 1024 * 1024


def _rules(**groups: object) -> dict[str, object]:
    return {"product_files": {"PHOTO": {"image/png": MB}}, **groups}


def test_payment_upload_groups_fail_closed_and_must_be_images() -> None:
    rules = parse_upload_rules(_rules(), max_file_bytes=10 * MB)
    assert rules is not None
    assert rules.allowed("PAYMENT_EVIDENCE", "") == {}
    assert rules.allowed("PAYMENT_QR", "") == {}
    with_payment = parse_upload_rules(
        _rules(
            payment_evidence={"image/png": MB, "image/jpeg": MB},
            payment_qr={"image/png": MB},
            additional_evidence={"application/pdf": MB, "video/mp4": 5 * MB},
            codecs={"video/mp4": {"video": ["h264"], "audio": ["aac"]}},
        ),
        max_file_bytes=10 * MB,
    )
    assert with_payment is not None
    # An evidence video without a codec rule makes the whole policy invalid (D-065).
    assert (
        parse_upload_rules(
            _rules(additional_evidence={"video/mp4": 5 * MB}), max_file_bytes=10 * MB
        )
        is None
    )
    assert with_payment.allowed("PAYMENT_EVIDENCE", "") == {"image/png": MB, "image/jpeg": MB}
    assert with_payment.allowed("ADDITIONAL_EVIDENCE", "")["video/mp4"] == 5 * MB
    assert (
        parse_upload_rules(_rules(payment_evidence={"application/pdf": MB}), max_file_bytes=10 * MB)
        is None
    )
    assert (
        parse_upload_rules(
            _rules(additional_evidence={"application/zip": MB}), max_file_bytes=10 * MB
        )
        is None
    )
