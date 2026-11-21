"""Money, rates and reward points (D-007 as amended by D-040 and D-053; PDF §9, §21, §53,
§55).

* Amounts are integer **paise** (₹1 = 100 paise). Floats are rejected everywhere.
* Rates are integer **basis points** (6.2% = 620 bps).
* A rate result **rounds down** to the paisa: any fraction of a paisa is dropped (owner
  decision D-053, superseding D-007's half up for rates). Example: ₹2,129 × 6.2% + ₹5 =
  ₹136.998 → **₹136.99**. For negative values it is symmetric (towards zero), so
  ``rate(-x) == -rate(x)`` and a recomputed reversal equals the negation.
* Every stored amount must fit PostgreSQL ``BIGINT``.
* Reward points: **1 point = ₹1** (100 paise, D-040). Point balances are stored exactly in
  paise and shown with two decimals, e.g. 4840 paise → ``"48.40"`` points.

The reward/commission rates below are the PDF defaults. At runtime the versioned policy
(``core.policy_versions`` / reward config, P6) supplies the values used for a transaction.
"""

from __future__ import annotations

from typing import Final, TypedDict

BIGINT_MIN: Final = -(2**63)
BIGINT_MAX: Final = 2**63 - 1
BPS_DENOMINATOR: Final = 10_000
PAISE_PER_RUPEE: Final = 100

DEFAULT_REWARD_RATE_BPS: Final = 620  # 6.2 % (§9)
DEFAULT_FIXED_REWARD_PAISE: Final = 500  # ₹5 (§9)
DEFAULT_REFERRAL_RATE_BPS: Final = 50  # 0.5 %, one level only (§21)
REWARD_POINT_VALUE_PAISE: Final = 100  # 1 point = ₹1 (D-040)


class MoneyJson(TypedDict):
    amount_paise: int
    display: str


def _require_int(name: str, value: object) -> int:
    # bool is an int subclass; reject it (and floats, Decimals, strings) explicitly.
    if type(value) is not int:
        raise TypeError(f"{name} must be an int, got {type(value).__name__}")
    return value


def ensure_bigint(value: int, *, name: str = "amount") -> int:
    _require_int(name, value)
    if not BIGINT_MIN <= value <= BIGINT_MAX:
        raise OverflowError(f"{name} does not fit in BIGINT")
    return value


def round_half_up_div(numerator: int, denominator: int) -> int:
    """``numerator / denominator`` rounded half up (symmetric for negatives)."""
    _require_int("numerator", numerator)
    _require_int("denominator", denominator)
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    magnitude = (abs(numerator) * 2 + denominator) // (2 * denominator)
    return magnitude if numerator >= 0 else -magnitude


def round_down_div(numerator: int, denominator: int) -> int:
    """``numerator / denominator`` with the fraction dropped (towards zero, symmetric).

    D-053: the rounding of every rate calculation."""
    _require_int("numerator", numerator)
    _require_int("denominator", denominator)
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    magnitude = abs(numerator) // denominator
    return magnitude if numerator >= 0 else -magnitude


def apply_rate_bps(amount_paise: int, rate_bps: int) -> int:
    """``amount × rate`` in paise, any fraction of a paisa dropped (D-053)."""
    ensure_bigint(amount_paise, name="amount_paise")
    _require_int("rate_bps", rate_bps)
    if rate_bps < 0:
        raise ValueError("rate_bps must not be negative")
    return ensure_bigint(round_down_div(amount_paise * rate_bps, BPS_DENOMINATOR))


def purchase_reward_paise(
    price_paise: int,
    *,
    rate_bps: int = DEFAULT_REWARD_RATE_BPS,
    fixed_paise: int = DEFAULT_FIXED_REWARD_PAISE,
) -> int:
    """Purchase reward (§9): ``round_down(price × rate) + fixed`` (D-053). The formula is
    authoritative over the PDF's mismatched examples (C-001, owner decision)."""
    ensure_bigint(price_paise, name="price_paise")
    ensure_bigint(fixed_paise, name="fixed_paise")
    if price_paise <= 0:
        raise ValueError("price_paise must be positive")
    if fixed_paise < 0:
        raise ValueError("fixed_paise must not be negative")
    return ensure_bigint(apply_rate_bps(price_paise, rate_bps) + fixed_paise)


def referral_commission_paise(
    gross_paise: int, *, rate_bps: int = DEFAULT_REFERRAL_RATE_BPS
) -> int:
    """One-level referral commission (§21): ``round_down(gross × rate)`` (D-053)."""
    ensure_bigint(gross_paise, name="gross_paise")
    if gross_paise <= 0:
        raise ValueError("gross_paise must be positive")
    return apply_rate_bps(gross_paise, rate_bps)


def _indian_grouping(whole: int) -> str:
    """12345678 -> '1,23,45,678' (lakh/crore grouping)."""
    digits = str(whole)
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail])


def _format_minor(value: int, *, always_decimals: bool) -> str:
    ensure_bigint(value)
    sign = "-" if value < 0 else ""
    whole, fraction = divmod(abs(value), PAISE_PER_RUPEE)
    grouped = _indian_grouping(whole)
    if fraction == 0 and not always_decimals:
        return f"{sign}{grouped}"
    return f"{sign}{grouped}.{fraction:02d}"


def format_inr(amount_paise: int) -> str:
    """Display rupees (§55): ``₹2,129``, ``₹48.40``, ``₹1,00,000``. Never raw paise."""
    text = _format_minor(amount_paise, always_decimals=False)
    return f"-₹{text[1:]}" if text.startswith("-") else f"₹{text}"


def format_inr_with_paise(amount_paise: int) -> str:
    """Rupees always with paise (reward messages, owner 2026-11-22): ``₹5.00``, ``₹11.26``."""
    text = _format_minor(amount_paise, always_decimals=True)
    return f"-₹{text[1:]}" if text.startswith("-") else f"₹{text}"


def format_reward_points(amount_paise: int) -> str:
    """Reward points with two decimals (D-040): 4840 paise → ``"48.40"``."""
    return _format_minor(
        amount_paise * PAISE_PER_RUPEE // REWARD_POINT_VALUE_PAISE, always_decimals=True
    )


def money_json(amount_paise: int) -> MoneyJson:
    """The API money shape: ``{"amount_paise": 212900, "display": "₹2,129"}``."""
    return {"amount_paise": ensure_bigint(amount_paise), "display": format_inr(amount_paise)}


def parse_rupees_to_paise(text: str) -> int:
    """Parse an admin-entered rupee amount (``"2,129.50"``) to paise without floats."""
    cleaned = text.strip().replace(",", "")
    negative = cleaned.startswith("-")
    cleaned = cleaned.removeprefix("-").removeprefix("₹")
    whole, _, fraction = cleaned.partition(".")
    if not whole.isdigit() or (fraction and (not fraction.isdigit() or len(fraction) > 2)):
        raise ValueError("Invalid rupee amount.")
    paise = int(whole) * PAISE_PER_RUPEE + int(fraction.ljust(2, "0") or "0")
    return ensure_bigint(-paise if negative else paise)
