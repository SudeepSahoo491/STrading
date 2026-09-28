"""FraudSignalService: anti-collusion signals for one order (PDF §40–§43; owner decision D-060:
"payment verification is a major anti-collusion mechanism").

**Signal → risk flag → investigation.** A signal never labels a user fraudulent, never rejects
an order and never punishes anyone by itself (§40); a *blocking* signal only stops automatic
completion so staff look at the order. Signals are internal: never shown to users (§41).

The signals use only data the backend already holds for security (the P3 device fingerprint
hashes and coarse networks, payout-destination HMACs and the order history):

=============================  ========  ========  =============================================
Signal                         Severity  Blocking  Meaning
=============================  ========  ========  =============================================
SELF_TRADE                     MEDIUM    yes       the buyer created the product being resold
SELF_TRADE_REPURCHASE          HIGH      yes       the buyer held a licence of this product before
SHARED_DEVICE                  HIGH      yes       buyer and seller used the same device (§41)
SHARED_PAYOUT_DESTINATION      HIGH      yes       they saved the same bank account or UPI ID (§40)
RECIPROCAL_TRADE               HIGH      yes       the seller bought from this buyer (A↔B, §42)
CIRCULAR_TRADE                 HIGH      yes       A → B → C → A in the window (§42)
REPEATED_PAIR                  MEDIUM    yes       the same buyer and seller traded repeatedly
NEAR_DUPLICATE_UTR             MEDIUM    yes       the UTR differs by one character from another
RAPID_RESALE                   MEDIUM    yes       the seller resells a licence acquired just now
ROLE_SWITCHING                 MEDIUM    yes       rapid buying and selling by the same account
SHARED_NETWORK                 LOW       no        the same coarse network (common under CGNAT)
REPETITIVE_AMOUNTS             LOW       no        many sales of the same amount in a short time
=============================  ========  ========  =============================================

Thresholds and windows come from the versioned ``fraud.signals`` policy (engineering
defaults). The full fraud engine with cases and scoring is P8.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.db.models.behaviour import FraudSignal
from strading.db.models.orders import Order
from strading.orders.policies import FraudSignalPolicy

Severity = Literal["LOW", "MEDIUM", "HIGH"]
_SCORES: Final[dict[str, int]] = {"LOW": 20, "MEDIUM": 50, "HIGH": 80}


@dataclass(frozen=True, slots=True)
class Signal:
    code: str
    severity: Severity
    blocking: bool
    user_id: uuid.UUID | None = None
    related_user_id: uuid.UUID | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def score(self) -> int:
        return _SCORES[self.severity]


_CREATOR = text("SELECT creator_user_id FROM core.products WHERE id = :product")
_PRIOR_LICENCE = text(
    "SELECT 1 FROM core.licenses WHERE product_id = :product AND grantee_user_id = :buyer LIMIT 1"
)
_SHARED_DEVICE = text(
    """
    SELECT 1 FROM core.devices a JOIN core.devices b
      ON a.device_fingerprint_hash = b.device_fingerprint_hash
    WHERE a.user_id = :buyer AND b.user_id = :seller LIMIT 1
    """
)
_SHARED_DESTINATION = text(
    """
    SELECT 1 FROM core.payout_destinations a JOIN core.payout_destinations b
      ON a.destination_hash = b.destination_hash
    WHERE a.seller_user_id = :buyer AND b.seller_user_id = :seller
      AND a.destination_hash IS NOT NULL LIMIT 1
    """
)
_SHARED_NETWORK = text(
    """
    SELECT 1 FROM core.user_sessions a JOIN core.user_sessions b ON a.ip_coarse = b.ip_coarse
    WHERE a.user_id = :buyer AND b.user_id = :seller AND a.ip_coarse IS NOT NULL
      AND a.last_seen_at >= :since AND b.last_seen_at >= :since LIMIT 1
    """
)
_PAIR_COUNT = text(
    """
    SELECT count(*) FROM core.orders
    WHERE buyer_user_id = :buyer AND seller_user_id = :seller AND status = 'COMPLETED'
      AND completed_at >= :since AND id <> :order
    """
)
_RECIPROCAL = text(
    """
    SELECT 1 FROM core.orders
    WHERE buyer_user_id = :seller AND seller_user_id = :buyer AND status = 'COMPLETED'
      AND completed_at >= :since LIMIT 1
    """
)
# Goods A → B now (seller A, buyer B). A cycle: B sold to C and C sold to A (A → B → C → A).
_CIRCULAR = text(
    """
    SELECT o2.buyer_user_id FROM core.orders o2 JOIN core.orders o3
      ON o3.seller_user_id = o2.buyer_user_id
    WHERE o2.seller_user_id = :buyer AND o3.buyer_user_id = :seller
      AND o2.buyer_user_id NOT IN (:buyer, :seller)
      AND o2.status = 'COMPLETED' AND o3.status = 'COMPLETED'
      AND o2.completed_at >= :since AND o3.completed_at >= :since
    LIMIT 1
    """
)
_LICENCE_ISSUED = text("SELECT issued_at FROM core.licenses WHERE id = :licence")
_ROLE_COUNTS = text(
    """
    SELECT
      (SELECT count(*) FROM core.orders WHERE buyer_user_id = :u AND status = 'COMPLETED'
         AND completed_at >= :since) AS bought,
      (SELECT count(*) FROM core.orders WHERE seller_user_id = :u AND status = 'COMPLETED'
         AND completed_at >= :since) AS sold
    """
)
_SAME_AMOUNT = text(
    """
    SELECT count(*) FROM core.orders
    WHERE seller_user_id = :seller AND amount_paise = :amount AND status = 'COMPLETED'
      AND completed_at >= :since
    """
)
_SIMILAR_UTRS = text(
    """
    SELECT DISTINCT utr_normalized FROM core.payment_evidence_submissions
    WHERE order_id <> :order AND utr_normalized % :utr AND utr_normalized <> :utr
    LIMIT 50
    """
)


def edit_distance_at_most_one(a: str, b: str) -> bool:
    """Whether ``a`` and ``b`` differ by exactly one substitution, insertion or deletion."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long_):
        if short[i] != long_[j]:
            if skipped:
                return False
            skipped = True
            j += 1
            continue
        i += 1
        j += 1
    return True


class FraudSignalService:
    def __init__(self, policy: FraudSignalPolicy) -> None:
        self._policy = policy

    async def evaluate(  # noqa: PLR0912 - one branch per signal in the table above
        self, session: AsyncSession, order: Order, *, utr: str | None, now: datetime
    ) -> list[Signal]:
        p = self._policy
        buyer, seller = order.buyer_user_id, order.seller_user_id
        pair = {"buyer": buyer, "seller": seller}
        signals: list[Signal] = []

        def add(code: str, severity: Severity, *, blocking: bool, **detail: Any) -> None:
            signals.append(Signal(code, severity, blocking, buyer, seller, dict(detail)))

        if order.listing_type == "RESALE":
            creator: uuid.UUID = (
                await session.execute(_CREATOR, {"product": order.product_id})
            ).scalar_one()
            if creator == buyer:
                add("SELF_TRADE", "MEDIUM", blocking=True)
        prior = await session.execute(_PRIOR_LICENCE, {"product": order.product_id, "buyer": buyer})
        if prior.first() is not None:
            add("SELF_TRADE_REPURCHASE", "HIGH", blocking=True)
        if (await session.execute(_SHARED_DEVICE, pair)).first() is not None:
            add("SHARED_DEVICE", "HIGH", blocking=True)
        if (await session.execute(_SHARED_DESTINATION, pair)).first() is not None:
            add("SHARED_PAYOUT_DESTINATION", "HIGH", blocking=True)
        since_network = now - timedelta(days=p.shared_network_window_days)
        network = await session.execute(_SHARED_NETWORK, {**pair, "since": since_network})
        if network.first() is not None:
            add("SHARED_NETWORK", "LOW", blocking=False)
        since_pair = now - timedelta(days=p.repeated_pair_window_days)
        repeated: int = (
            await session.execute(_PAIR_COUNT, {**pair, "since": since_pair, "order": order.id})
        ).scalar_one()
        if repeated >= p.repeated_pair_threshold:
            add("REPEATED_PAIR", "MEDIUM", blocking=True, completed_orders=int(repeated))
        since_reciprocal = now - timedelta(days=p.reciprocal_window_days)
        if (await session.execute(_RECIPROCAL, {**pair, "since": since_reciprocal})).first():
            add("RECIPROCAL_TRADE", "HIGH", blocking=True)
        since_circular = now - timedelta(days=p.circular_window_days)
        if (await session.execute(_CIRCULAR, {**pair, "since": since_circular})).first():
            add("CIRCULAR_TRADE", "HIGH", blocking=True)
        if order.source_license_id is not None:
            issued: datetime | None = (
                await session.execute(_LICENCE_ISSUED, {"licence": order.source_license_id})
            ).scalar_one_or_none()
            if issued is not None and issued >= now - timedelta(hours=p.rapid_resale_hours):
                add("RAPID_RESALE", "MEDIUM", blocking=True)
        since_roles = now - timedelta(hours=p.role_switch_window_hours)
        for user in (buyer, seller):
            counts = (await session.execute(_ROLE_COUNTS, {"u": user, "since": since_roles})).one()
            if counts.bought >= p.role_switch_min_each and counts.sold >= p.role_switch_min_each:
                add("ROLE_SWITCHING", "MEDIUM", blocking=True)
                break
        since_amounts = now - timedelta(days=p.repetitive_amount_window_days)
        same: int = (
            await session.execute(
                _SAME_AMOUNT,
                {"seller": seller, "amount": order.amount_paise, "since": since_amounts},
            )
        ).scalar_one()
        if same >= p.repetitive_amount_threshold:
            add("REPETITIVE_AMOUNTS", "LOW", blocking=False, count=int(same))
        if utr is not None:
            similar: list[str] = list(
                (await session.execute(_SIMILAR_UTRS, {"order": order.id, "utr": utr})).scalars()
            )
            if any(edit_distance_at_most_one(utr, other) for other in similar):
                add("NEAR_DUPLICATE_UTR", "MEDIUM", blocking=True)
        return signals

    @staticmethod
    async def record(session: AsyncSession, order_id: uuid.UUID, signals: list[Signal]) -> None:
        """Append the signals (once per order and code; a re-run adds nothing)."""
        for signal in signals:
            await session.execute(
                pg_insert(FraudSignal)
                .values(
                    id=uuid7(),
                    order_id=order_id,
                    user_id=signal.user_id,
                    related_user_id=signal.related_user_id,
                    signal_code=signal.code,
                    severity=signal.severity,
                    blocking=signal.blocking,
                    score=signal.score,
                    detail=signal.detail,
                )
                .on_conflict_do_nothing(
                    index_elements=["order_id", "signal_code"],
                    index_where=text("order_id IS NOT NULL"),
                )
            )
