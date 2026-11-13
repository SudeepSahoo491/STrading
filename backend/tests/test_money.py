"""Money library (D-007 as amended by D-040; C-001: the formula wins)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from strading.domain.money import (
    BIGINT_MAX,
    apply_rate_bps,
    ensure_bigint,
    format_inr,
    format_reward_points,
    money_json,
    parse_rupees_to_paise,
    purchase_reward_paise,
    referral_commission_paise,
    round_down_div,
    round_half_up_div,
)

# Realistic range: ₹0.01 up to ₹1 crore.
prices = st.integers(min_value=1, max_value=1_000_000_000)
rates = st.integers(min_value=0, max_value=10_000)


# ---------------------------------------------------------------- P2 verification values
@pytest.mark.parametrize(
    ("price_paise", "reward_paise"),
    [
        (200_000, 12_900),  # ₹2,000 -> ₹129.00 (PDF §9, §12 LOT-002, §78)
        (70_000, 4_840),  # ₹700 -> ₹48.40
        (500_000, 31_500),  # ₹5,000 -> ₹315.00
    ],
)
def test_reward_formula_examples(price_paise: int, reward_paise: int) -> None:
    assert purchase_reward_paise(price_paise) == reward_paise


def test_referral_commission_example() -> None:
    assert referral_commission_paise(200_000) == 1_000  # ₹2,000 -> ₹10.00


def test_rate_results_round_down_to_the_paisa() -> None:
    # Owner decision D-053: ₹2,129 × 6.2% + ₹5 = ₹136.998 → ₹136.99, never ₹137.00.
    assert apply_rate_bps(212_900, 620) == 13_199
    assert purchase_reward_paise(212_900) == 13_699
    assert referral_commission_paise(199) == 0  # 0.995 paisa → 0
    assert referral_commission_paise(212_900) == 1_064  # 1,064.5 paise → 1,064
    assert apply_rate_bps(-212_900, 620) == -13_199  # symmetric: reversals negate exactly


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [(5, 10, 0), (9, 10, 0), (10, 10, 1), (19, 10, 1), (-9, 10, 0), (-19, 10, -1), (0, 7, 0)],
)
def test_round_down_boundaries(numerator: int, denominator: int, expected: int) -> None:
    assert round_down_div(numerator, denominator) == expected


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [(5, 10, 1), (4, 10, 0), (15, 10, 2), (25, 10, 3), (-5, 10, -1), (-4, 10, 0), (0, 7, 0)],
)
def test_round_half_up_boundaries(numerator: int, denominator: int, expected: int) -> None:
    assert round_half_up_div(numerator, denominator) == expected


# ---------------------------------------------------------------- properties
@given(st.integers(min_value=-(10**15), max_value=10**15), st.integers(1, 10**6))
def test_rounding_matches_decimal_half_up(numerator: int, denominator: int) -> None:
    expected = (Decimal(numerator) / Decimal(denominator)).quantize(
        Decimal(1), rounding=ROUND_HALF_UP
    )
    assert round_half_up_div(numerator, denominator) == int(expected)


@given(st.integers(min_value=-(10**15), max_value=10**15), st.integers(1, 10**6))
def test_rounding_is_symmetric(numerator: int, denominator: int) -> None:
    assert round_half_up_div(-numerator, denominator) == -round_half_up_div(numerator, denominator)


@given(st.integers(min_value=-(10**15), max_value=10**15), st.integers(1, 10**6))
def test_rounding_error_is_at_most_half(numerator: int, denominator: int) -> None:
    error = abs(
        Fraction(round_half_up_div(numerator, denominator)) - Fraction(numerator, denominator)
    )
    assert error <= Fraction(1, 2)


@given(prices, rates)
def test_rate_application_never_exceeds_the_exact_value(price: int, rate: int) -> None:
    # D-053: the fraction of a paisa is dropped, so the result is within one paisa below.
    exact = Fraction(price * rate, 10_000)
    assert 0 <= exact - apply_rate_bps(price, rate) < 1


@given(st.integers(min_value=-(10**15), max_value=10**15), st.integers(1, 10**6))
def test_round_down_is_symmetric(numerator: int, denominator: int) -> None:
    assert round_down_div(-numerator, denominator) == -round_down_div(numerator, denominator)


@given(prices, prices)
def test_reward_is_monotonic_in_price(a: int, b: int) -> None:
    low, high = sorted((a, b))
    assert purchase_reward_paise(low) <= purchase_reward_paise(high)


@given(prices)
def test_reward_is_always_at_least_the_fixed_part(price: int) -> None:
    assert purchase_reward_paise(price) >= 500


@given(prices)
def test_commission_never_exceeds_one_percent(price: int) -> None:
    assert 0 <= referral_commission_paise(price) <= price // 100 + 1


@given(st.integers(min_value=-(10**12), max_value=10**12))
def test_format_parse_round_trip(paise: int) -> None:
    assert parse_rupees_to_paise(format_inr(paise)) == paise


# ---------------------------------------------------------------- formatting
@pytest.mark.parametrize(
    ("paise", "display"),
    [
        (212_900, "₹2,129"),
        (4_840, "₹48.40"),
        (12_900, "₹129"),
        (1, "₹0.01"),
        (0, "₹0"),
        (10_000_000, "₹1,00,000"),
        (1_234_567_890, "₹1,23,45,678.90"),
        (-4_840, "-₹48.40"),
    ],
)
def test_format_inr_indian_grouping(paise: int, display: str) -> None:
    assert format_inr(paise) == display


@pytest.mark.parametrize(
    ("paise", "points"),
    [(4_840, "48.40"), (12_900, "129.00"), (1, "0.01"), (10_000_000, "1,00,000.00")],
)
def test_reward_points_have_two_decimals(paise: int, points: str) -> None:
    assert format_reward_points(paise) == points  # 1 point = ₹1 (D-040)


def test_money_json_shape() -> None:
    assert money_json(212_900) == {"amount_paise": 212_900, "display": "₹2,129"}


# ---------------------------------------------------------------- rejection
@pytest.mark.parametrize("bad", [1.5, True, "100", Decimal("1")])
def test_non_integers_are_rejected(bad: object) -> None:
    with pytest.raises(TypeError):
        purchase_reward_paise(bad)  # type: ignore[arg-type]


def test_bigint_overflow_is_rejected() -> None:
    with pytest.raises(OverflowError):
        ensure_bigint(BIGINT_MAX + 1)
    with pytest.raises(OverflowError):
        apply_rate_bps(BIGINT_MAX, 10_000 + 1)


@pytest.mark.parametrize(
    ("call", "kwargs"),
    [
        (purchase_reward_paise, {"price_paise": 0}),
        (purchase_reward_paise, {"price_paise": 100, "fixed_paise": -1}),
        (referral_commission_paise, {"gross_paise": -5}),
        (apply_rate_bps, {"amount_paise": 100, "rate_bps": -1}),
    ],
)
def test_invalid_amounts_are_rejected(call: object, kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError, match="must"):
        call(**kwargs)  # type: ignore[operator]


@pytest.mark.parametrize("text", ["12.345", "abc", "", "1.2.3", "₹-"])
def test_parse_rejects_malformed_amounts(text: str) -> None:
    with pytest.raises(ValueError, match="Invalid rupee amount"):
        parse_rupees_to_paise(text)


def test_zero_denominator_is_rejected() -> None:
    with pytest.raises(ValueError, match="denominator"):
        round_half_up_div(1, 0)
