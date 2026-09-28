"""The D-055 order state machine and the D-061 settlement mapping (pure)."""

from __future__ import annotations

import itertools

import pytest

from strading.db.models.orders import ORDER_STATUSES
from strading.orders.state import (
    FREEZABLE,
    OPEN,
    TERMINAL,
    can_transition,
    releases_listing,
    settlement_can_transition,
    settlement_target,
)

ALLOWED = {
    ("AWAITING_BUYER_EVIDENCE", "AWAITING_SELLER_EVIDENCE"),
    ("AWAITING_BUYER_EVIDENCE", "EXPIRED"),
    ("AWAITING_BUYER_EVIDENCE", "CANCELLED"),
    ("AWAITING_BUYER_EVIDENCE", "FROZEN"),
    ("AWAITING_SELLER_EVIDENCE", "VERIFYING"),
    ("AWAITING_SELLER_EVIDENCE", "CANCELLED"),
    ("AWAITING_SELLER_EVIDENCE", "FROZEN"),
    ("VERIFYING", "UNDER_REVIEW"),
    ("VERIFYING", "COMPLETED"),
    ("VERIFYING", "CANCELLED"),
    ("VERIFYING", "FROZEN"),
    ("UNDER_REVIEW", "COMPLETED"),
    ("UNDER_REVIEW", "REJECTED"),
    ("UNDER_REVIEW", "CANCELLED"),
    ("UNDER_REVIEW", "FROZEN"),
    ("FROZEN", "REJECTED"),
    ("FROZEN", "CANCELLED"),
}


def test_the_stored_states_are_exactly_the_d055_set() -> None:
    assert set(ORDER_STATUSES) == {
        "AWAITING_BUYER_EVIDENCE",
        "AWAITING_SELLER_EVIDENCE",
        "VERIFYING",
        "UNDER_REVIEW",
        "COMPLETED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
        "FROZEN",
    }
    assert "VERIFIED" not in ORDER_STATUSES  # history only (D-055)
    assert "REVERSED" not in ORDER_STATUSES  # no reversed order state in P6 (D-055 item e)


@pytest.mark.parametrize(("current", "target"), list(itertools.product(ORDER_STATUSES, repeat=2)))
def test_the_transition_table(current: str, target: str) -> None:
    assert can_transition(current, target) is ((current, target) in ALLOWED)


def test_terminal_states_never_change() -> None:
    for state, target in itertools.product(TERMINAL, ORDER_STATUSES):
        assert not can_transition(state, target)


def test_frozen_returns_only_to_where_it_came_from() -> None:
    for origin in FREEZABLE:
        assert can_transition("FROZEN", origin, frozen_from=origin)
        for other in FREEZABLE - {origin}:
            assert not can_transition("FROZEN", other, frozen_from=origin)


def test_buyer_evidence_comes_before_seller_evidence() -> None:
    # D-055 item a: no way to skip the seller-evidence state or the buyer-evidence state.
    assert not can_transition("AWAITING_BUYER_EVIDENCE", "VERIFYING")
    assert not can_transition("AWAITING_BUYER_EVIDENCE", "COMPLETED")
    assert not can_transition("AWAITING_SELLER_EVIDENCE", "COMPLETED")


def test_only_the_buyer_window_expires() -> None:
    # D-055 item d.
    assert [s for s in OPEN if can_transition(s, "EXPIRED")] == ["AWAITING_BUYER_EVIDENCE"]


def test_the_listing_is_released_only_without_a_sale() -> None:
    assert releases_listing("EXPIRED")
    assert releases_listing("CANCELLED")
    assert releases_listing("REJECTED")  # D-055 item c
    assert not releases_listing("COMPLETED")


@pytest.mark.parametrize(
    ("order_status", "current", "expected"),
    [
        ("AWAITING_SELLER_EVIDENCE", "PENDING_BUYER_EVIDENCE", "PENDING_SELLER_EVIDENCE"),
        ("VERIFYING", "PENDING_SELLER_EVIDENCE", "VERIFYING"),
        ("UNDER_REVIEW", "VERIFYING", "UNDER_REVIEW"),
        ("FROZEN", "VERIFYING", "FROZEN"),
        ("CANCELLED", "PENDING_BUYER_EVIDENCE", "REJECTED"),
        ("EXPIRED", "PENDING_BUYER_EVIDENCE", "REJECTED"),
        ("REJECTED", "UNDER_REVIEW", "REJECTED"),
        # D-061 item d: a frozen settlement does not follow the order's progress ...
        ("VERIFYING", "FROZEN", None),
        ("UNDER_REVIEW", "FROZEN", None),
        # ... but ends when the order ends without a sale.
        ("CANCELLED", "FROZEN", "REJECTED"),
        ("REJECTED", "FROZEN", "REJECTED"),
        # COMPLETED is written by the finalization transaction only (VERIFIED, then COMPLETED).
        ("COMPLETED", "VERIFYING", None),
    ],
)
def test_the_settlement_follows_the_order(
    order_status: str, current: str, expected: str | None
) -> None:
    assert settlement_target(order_status, current) == expected


def test_the_settlement_completes_only_after_verified() -> None:
    assert settlement_can_transition("VERIFIED", "COMPLETED")
    for state in ("PENDING_BUYER_EVIDENCE", "PENDING_SELLER_EVIDENCE", "VERIFYING", "FROZEN"):
        assert not settlement_can_transition(state, "COMPLETED")
    assert settlement_can_transition("FROZEN", "VERIFIED")  # the staff decision (D-061 d)
    assert not settlement_can_transition("FROZEN", "PENDING_SELLER_EVIDENCE")
