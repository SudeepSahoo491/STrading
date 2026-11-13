"""P8 unit tests: statistical price anomaly, price jumps, risk combination, penalty amounts,
policies, network comparison and point display (owner decisions D-076; D-077)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from strading.auth.network_intel import NetworkFacts, UnavailableNetworkIntelligence, compare
from strading.behaviour.policies import RecoveryPolicy
from strading.behaviour.views import change_text, points_text
from strading.core.errors import AppError
from strading.fraud.listing_checks import price_anomaly, price_jump
from strading.fraud.policies import FraudRiskPolicy
from strading.fraud.risk import classify_signals, worst
from strading.penalties.false_utr import validate_penalty_amount
from strading.referrals.accountability import AccountabilityPolicy

RISK = FraudRiskPolicy(
    price_lookback_days=90,
    price_min_sample=5,
    price_medium_z_x100=300,
    price_high_z_x100=500,
    jump_window_days=30,
    jump_medium_bps=20_000,
    jump_high_bps=40_000,
    signal_lookback_days=30,
    mediums_for_high=2,
    referral_burst_count=5,
    referral_burst_hours=24,
    device_cluster_accounts=3,
    destination_cluster_accounts=2,
    accumulation_window_days=7,
    commission_accumulation_paise=1_000_000,
    reward_accumulation_paise=2_000_000,
    payment_abuse_window_days=30,
    payment_abuse_help_requests=3,
)
SAMPLE = [100_000, 110_000, 120_000, 130_000, 140_000, 150_000]


def test_too_little_history_is_insufficient_data_never_an_invented_price() -> None:
    result = price_anomaly(10_000_000, SAMPLE[:4], policy=RISK)
    assert (result.result, result.sample_size, result.robust_z_x100) == (
        "INSUFFICIENT_DATA",
        4,
        None,
    )


@pytest.mark.parametrize(
    ("price", "expected"),
    [(125_000, "LOW"), (230_000, "MEDIUM"), (1_000_000, "HIGH"), (10_000, "HIGH")],
)
def test_price_anomaly_classes_are_relative_to_the_sample(price: int, expected: str) -> None:
    assert price_anomaly(price, SAMPLE, policy=RISK).result == expected


def test_identical_prices_flag_only_a_different_price() -> None:
    same = [50_000] * 6
    assert price_anomaly(50_000, same, policy=RISK).result == "LOW"
    assert price_anomaly(60_000, same, policy=RISK).result == "HIGH"


@given(st.integers(min_value=10_100, max_value=1_000_000))
def test_the_same_price_class_for_any_scale(price: int) -> None:
    """Relative, not absolute: scaling every price keeps the class (no per-type limits)."""
    base = price_anomaly(price, SAMPLE, policy=RISK).result
    scaled = price_anomaly(price * 3, [p * 3 for p in SAMPLE], policy=RISK).result
    assert base == scaled


def test_price_jumps() -> None:
    assert price_jump(100_000, None, policy=RISK) == ("NOT_APPLICABLE", None)
    assert price_jump(150_000, 100_000, policy=RISK) == ("LOW", 15_000)
    assert price_jump(250_000, 100_000, policy=RISK) == ("MEDIUM", 25_000)
    assert price_jump(400_000, 100_000, policy=RISK) == ("HIGH", 40_000)


def test_one_heuristic_never_punishes_but_high_or_several_mediums_mean_review() -> None:
    assert classify_signals([], mediums_for_high=2) == "LOW"
    assert classify_signals([("SHARED_NETWORK", "LOW")] * 5, mediums_for_high=2) == "LOW"
    assert classify_signals([("RAPID_RELIST", "MEDIUM")] * 3, mediums_for_high=2) == "MEDIUM"
    assert (
        classify_signals([("RAPID_RELIST", "MEDIUM"), ("PRICE_JUMP", "MEDIUM")], mediums_for_high=2)
        == "HIGH"
    )
    assert classify_signals([("SHARED_DEVICE", "HIGH")], mediums_for_high=2) == "HIGH"
    assert worst("LOW", "MEDIUM") == "MEDIUM"


@pytest.mark.parametrize("amount", [1, 12_345, 250_000_00, 9_223_372_036_854_775_807])
def test_the_admin_enters_any_positive_penalty_amount(amount: int) -> None:
    """Owner Q-054: no formula, fixed amount, minimum or maximum; only a valid amount."""
    assert validate_penalty_amount(amount) == amount


@pytest.mark.parametrize("amount", [0, -1, True, 1.5, "100", None, 9_223_372_036_854_775_808])
def test_an_invalid_penalty_amount_is_refused(amount: object) -> None:
    with pytest.raises(AppError) as caught:
        validate_penalty_amount(amount)
    assert caught.value.code.value == "VALIDATION_ERROR"


def test_the_behaviour_policies_hold_the_owner_values() -> None:
    policy = RecoveryPolicy(
        recovery_step_tenths=1,
        daily_recovery_cap_tenths=10,
        max_points_tenths=100,
        first_restore_tenths=5,
    )
    assert policy.first_restore_tenths == 5
    with pytest.raises(ValidationError):  # the maximum is 10.0, whatever a policy says
        RecoveryPolicy(
            recovery_step_tenths=1,
            daily_recovery_cap_tenths=10,
            max_points_tenths=90,
            first_restore_tenths=5,
        )
    rules = AccountabilityPolicy(
        distinct_restricted_threshold=10,
        first_sequence_count=4,
        qualifying_statuses=("BLOCKED", "FROZEN", "SUSPENDED"),
    )
    assert rules.first_sequence_count == 4
    with pytest.raises(ValidationError):  # PERMANENTLY_RESTRICTED is retired (D-076)
        AccountabilityPolicy(
            distinct_restricted_threshold=10,
            first_sequence_count=4,
            qualifying_statuses=("PERMANENTLY_RESTRICTED",),  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("tenths", "points", "change"),
    [(100, "10.0", "+10.0"), (45, "4.5", "+4.5"), (40, "4.0", "+4.0"), (1, "0.1", "+0.1")],
)
def test_points_are_shown_as_text(tenths: int, points: str, change: str) -> None:
    assert points_text(tenths) == points
    assert change_text(tenths) == change
    assert change_text(-tenths) == "-" + change[1:]
    assert change_text(0) == "0.0"


@pytest.mark.anyio
async def test_without_a_provider_network_signals_are_unavailable() -> None:
    assert await UnavailableNetworkIntelligence().lookup("10.1.1.0/24") is None
    now = datetime.now(UTC)
    assert compare(None, now, None, now) == []
    assert compare(NetworkFacts(asn=1), now, None, now) == []


def test_asn_changes_and_impossible_travel() -> None:
    now = datetime.now(UTC)
    delhi = NetworkFacts(asn=64500, latitude=28.61, longitude=77.21)
    mumbai = NetworkFacts(asn=64500, latitude=19.08, longitude=72.88)
    new_york = NetworkFacts(asn=64501, latitude=40.71, longitude=-74.01)
    assert compare(delhi, now - timedelta(hours=3), mumbai, now) == []  # ~1150 km in 3 h
    assert compare(delhi, now - timedelta(minutes=30), mumbai, now) == ["IMPOSSIBLE_TRAVEL"]
    assert compare(delhi, now - timedelta(days=2), new_york, now) == ["ASN_CHANGED"]
    assert compare(NetworkFacts(asn=1), now, NetworkFacts(asn=1), now) == []
