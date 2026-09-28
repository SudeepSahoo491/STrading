"""The canonical order state machine (owner decision D-055) and the settlement mapping (D-061).

Pure and deterministic: the services check every transition here first, and a trigger in
migration 0008 enforces the same table for every database role (defence in depth).

Stored states::

    AWAITING_BUYER_EVIDENCE ─(buyer evidence accepted)─► AWAITING_SELLER_EVIDENCE
        │  ├─(29-minute timeout)─► EXPIRED
        │  └─(buyer cancel)─► CANCELLED                 (seller evidence accepted)
        │                                                         ▼
        │                         VERIFYING ─(problem / uncertainty)─► UNDER_REVIEW
        │                             └─(every control passes)─┐   (staff approve / reject)
        │                                                      ▼         ▼        ▼
        │                                         VERIFIED ─► COMPLETED   …   REJECTED
    any open state ─(staff/fraud)─► FROZEN ─► the state it came from, REJECTED or CANCELLED

``VERIFIED`` is written only to the status history, immediately followed by ``COMPLETED`` in
the one §56 finalization transaction, so no committed "verified but not finalized" order
exists (D-055).
"""

from __future__ import annotations

from typing import Final, Literal

OrderStatus = Literal[
    "AWAITING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE",
    "VERIFYING",
    "UNDER_REVIEW",
    "COMPLETED",
    "REJECTED",
    "EXPIRED",
    "CANCELLED",
    "FROZEN",
]
SettlementStatus = Literal[
    "PENDING_BUYER_EVIDENCE",
    "PENDING_SELLER_EVIDENCE",
    "VERIFYING",
    "VERIFIED",
    "REJECTED",
    "UNDER_REVIEW",
    "FROZEN",
    "COMPLETED",
    "REVERSED",
]

TERMINAL: Final[frozenset[str]] = frozenset({"COMPLETED", "REJECTED", "EXPIRED", "CANCELLED"})
OPEN: Final[frozenset[str]] = frozenset(
    {"AWAITING_BUYER_EVIDENCE", "AWAITING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW", "FROZEN"}
)
FREEZABLE: Final[frozenset[str]] = OPEN - {"FROZEN"}
# Pre-verification states the app shows as "pending" (§0A, §62).
PENDING_DISPLAY: Final[frozenset[str]] = frozenset(
    {"AWAITING_BUYER_EVIDENCE", "AWAITING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW"}
)

_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "AWAITING_BUYER_EVIDENCE": frozenset(
        {"AWAITING_SELLER_EVIDENCE", "EXPIRED", "CANCELLED", "FROZEN"}
    ),
    "AWAITING_SELLER_EVIDENCE": frozenset({"VERIFYING", "CANCELLED", "FROZEN"}),
    "VERIFYING": frozenset({"UNDER_REVIEW", "COMPLETED", "CANCELLED", "FROZEN"}),
    "UNDER_REVIEW": frozenset({"COMPLETED", "REJECTED", "CANCELLED", "FROZEN"}),
    # FROZEN also returns to the state it came from (checked with ``frozen_from``).
    "FROZEN": frozenset({"REJECTED", "CANCELLED"}),
}


def can_transition(current: str, target: str, *, frozen_from: str | None = None) -> bool:
    """Whether the D-055 table allows ``current`` → ``target``."""
    if current in TERMINAL or current == target:
        return False
    if current == "FROZEN" and frozen_from is not None and target == frozen_from:
        return True
    return target in _TRANSITIONS.get(current, frozenset())


def releases_listing(target: str) -> bool:
    """A terminal state without a sale releases the one-copy listing (D-055 item c, §17)."""
    return target in {"EXPIRED", "CANCELLED", "REJECTED"}


# ---- settlement mapping (D-061 item c) ------------------------------------------------------
_SETTLEMENT_FOR_ORDER: Final[dict[str, str]] = {
    "AWAITING_BUYER_EVIDENCE": "PENDING_BUYER_EVIDENCE",
    "AWAITING_SELLER_EVIDENCE": "PENDING_SELLER_EVIDENCE",
    "VERIFYING": "VERIFYING",
    "UNDER_REVIEW": "UNDER_REVIEW",
    "REJECTED": "REJECTED",
    "EXPIRED": "REJECTED",
    "CANCELLED": "REJECTED",
    "FROZEN": "FROZEN",
}
_SETTLEMENT_TRANSITIONS: Final[dict[str, frozenset[str]]] = {
    "PENDING_BUYER_EVIDENCE": frozenset({"PENDING_SELLER_EVIDENCE", "REJECTED", "FROZEN"}),
    "PENDING_SELLER_EVIDENCE": frozenset({"VERIFYING", "REJECTED", "FROZEN"}),
    "VERIFYING": frozenset({"UNDER_REVIEW", "VERIFIED", "REJECTED", "FROZEN"}),
    "UNDER_REVIEW": frozenset({"VERIFIED", "REJECTED", "FROZEN"}),
    # D-061 item d: a frozen settlement leaves FROZEN only by a staff decision.
    "FROZEN": frozenset({"VERIFIED", "REJECTED"}),
    "VERIFIED": frozenset({"COMPLETED"}),
    "COMPLETED": frozenset({"REVERSED"}),  # refunds, P9 (no P6 caller)
}


def settlement_target(order_status: str, current_settlement: str) -> str | None:
    """The settlement state that should follow an order moving to ``order_status``, or
    ``None`` when it stays as it is. A frozen settlement does not follow the order's progress
    (D-056 item d, D-061 item d); it only ends when the order ends without a sale."""
    target = _SETTLEMENT_FOR_ORDER.get(order_status)
    if target is None or target == current_settlement:
        return None
    if current_settlement == "FROZEN" and target != "REJECTED":
        return None
    if target not in _SETTLEMENT_TRANSITIONS.get(current_settlement, frozenset()):
        return None
    return target


def settlement_can_transition(current: str, target: str) -> bool:
    return target in _SETTLEMENT_TRANSITIONS.get(current, frozenset())
