"""The Balance Record: the detailed selling-capacity history (owner decision D-084, superseding
PDF §31's "no combined balance" and D-065's "Sell screen only" for this view).

Every recorded event that changes the user's resale-listing capacity, with the **remaining
selling capacity** after it, newest first:

* **Income** — ``BUY`` (the purchase value of a completed purchase), ``REWARD`` (the purchase
  reward, the ₹5 successful-sale reward, the first-1000 promotional bonus), ``COMMISSION`` (the
  0.5 % referral commission) and ``SYSTEM`` (a listing returned when it is cancelled or expires,
  a positive recorded adjustment ("Method 1"), a referral milestone box, a bonus unlock).
* **Expense** — ``SELL`` (capacity reserved when a resale listing is published; the sale itself
  adds no second row, because the reservation becomes the sale) and ``SYSTEM`` (a negative
  recorded adjustment, refund corrections, reversals, a bonus lock or revocation).

The remaining value is reconstructed from the recorded events only. The private SUPER_ADMIN
override ("Method 2", D-080 item 3) is never a row and is **excluded** from the remaining values
(owner, D-084), so the last value can differ from the Sell screen's maximum. The value is the
capacity calculation of ``listings.capacity`` term by term (lots plus adjustments, minus
consumptions and open reservations), so it always reconciles with ``pooled_total`` minus the
override total.

While pooled capacity is not legally enabled (§12; ``ITEM_BOUND``), capacity credits grant
nothing, so the rows are shown without the remaining value (``remaining_shown = false``).

It is a listing limit, never cash, a wallet or anything withdrawable (§22, §79).
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.context import AuthContext
from strading.core.envelope import ErrorDetail, money_out
from strading.core.errors import AppError, ErrorCode
from strading.core.pagination import cursor_datetime, encode_cursor
from strading.listings import capacity
from strading.rewards.views import (
    PROMOTION_DESCRIPTION,
    BalanceRecordEventOut,
    BalanceRecordOut,
)

RecordSide = Literal["INCOME", "EXPENSE"]
RecordCategory = Literal["ALL", "BUY", "REWARD", "COMMISSION", "SYSTEM", "SELL"]
CATEGORIES: Final[dict[str, frozenset[str]]] = {
    "INCOME": frozenset({"ALL", "BUY", "REWARD", "COMMISSION", "SYSTEM"}),
    "EXPENSE": frozenset({"ALL", "SELL", "SYSTEM"}),
}
_SORT: Final = "balance_record"
REMAINING_LABEL: Final = "Remaining selling capacity"

# Each recorded capacity event of one user, with the running remaining value over all of them.
# ``k`` orders events at the same instant (a purchase's value before its reward).
_EVENTS = """
WITH ev AS (
    SELECT l.created_at AS at, o.public_id || '#1' AS k, 'BUY' AS type, 'BUY' AS category,
           l.principal_value_paise AS amount, o.public_id AS ref, p.title AS title,
           CAST(NULL AS text) AS note
    FROM ledger.resale_capacity_lots l
    JOIN core.orders o ON o.id = l.source_order_id
    JOIN core.products p ON p.id = o.product_id
    WHERE l.user_id = :u
    UNION ALL
    SELECT l.created_at, o.public_id || '#2', 'PURCHASE_REWARD', 'REWARD',
           l.reward_value_paise, o.public_id, p.title, NULL
    FROM ledger.resale_capacity_lots l
    JOIN core.orders o ON o.id = l.source_order_id
    JOIN core.products p ON p.id = o.product_id
    WHERE l.user_id = :u AND l.reward_value_paise > 0
    UNION ALL
    SELECT a.created_at,
           COALESCE(ro.public_id || CASE a.source_type WHEN 'PURCHASE_PRICE' THEN '#1'
                                                       ELSE '#2' END,
                    a.public_id || '#1'),
           CASE a.source_type
               WHEN 'PURCHASE_PRICE' THEN 'BUY'
               WHEN 'PURCHASE_REWARD' THEN 'PURCHASE_REWARD'
               WHEN 'SELLER_SALE_REWARD' THEN 'SALE_REWARD'
               WHEN 'SELLER_SALE_REWARD_REVERSAL' THEN 'SALE_REWARD_REVERSED'
               WHEN 'REFERRAL_COMMISSION' THEN 'COMMISSION'
               WHEN 'REFERRAL_COMMISSION_REVERSAL' THEN 'COMMISSION_REVERSED'
               WHEN 'PROMOTIONAL_BONUS' THEN 'PROMOTIONAL_BONUS'
               WHEN 'PROMOTIONAL_BONUS_LOCK' THEN 'BONUS_LOCKED'
               WHEN 'PROMOTIONAL_BONUS_UNLOCK' THEN 'BONUS_UNLOCKED'
               WHEN 'PROMOTIONAL_BONUS_REVOCATION' THEN 'BONUS_REVOKED'
               WHEN 'REFERRAL_MILESTONE' THEN 'MILESTONE_REWARD'
               WHEN 'SELLER_OVERPAYMENT' THEN 'OVERPAYMENT_CORRECTION'
               ELSE CASE WHEN a.case_id IS NOT NULL THEN 'REFUND_CORRECTION'
                         ELSE 'CAPACITY_CORRECTION' END
           END,
           CASE a.source_type
               WHEN 'PURCHASE_PRICE' THEN 'BUY'
               WHEN 'PURCHASE_REWARD' THEN 'REWARD'
               WHEN 'SELLER_SALE_REWARD' THEN 'REWARD'
               WHEN 'PROMOTIONAL_BONUS' THEN 'REWARD'
               WHEN 'REFERRAL_COMMISSION' THEN 'COMMISSION'
               ELSE 'SYSTEM'
           END,
           a.amount_paise, COALESCE(ro.public_id, a.public_id), rp.title, a.user_note
    FROM ledger.resale_capacity_adjustments a
    -- D-147, D-150: a purchase without a lot names its order and product in its price and
    -- reward rows, exactly like a lot's two rows.
    LEFT JOIN core.orders ro ON a.source_type IN ('PURCHASE_PRICE', 'PURCHASE_REWARD')
                            AND ro.id = a.source_ref
    LEFT JOIN core.products rp ON rp.id = ro.product_id
    WHERE a.user_id = :u
    UNION ALL
    SELECT r.created_at, li.public_id || '#1', 'LISTED', 'SELL', -r.reserved_paise,
           li.public_id, p.title, NULL
    FROM ledger.resale_capacity_reservations r
    JOIN core.listings li ON li.id = r.listing_id
    JOIN core.products p ON p.id = li.product_id
    WHERE r.user_id = :u
    UNION ALL
    SELECT c.created_at, li.public_id || '#2', 'LISTING_RETURNED', 'SYSTEM', r.reserved_paise,
           li.public_id, p.title, NULL
    FROM ledger.resale_capacity_reservation_closures c
    JOIN ledger.resale_capacity_reservations r ON r.id = c.reservation_id
    JOIN core.listings li ON li.id = r.listing_id
    JOIN core.products p ON p.id = li.product_id
    WHERE r.user_id = :u AND c.kind = 'RELEASED'
    UNION ALL
    -- A sale turns its reservation into consumption: normally the same amount (no row); any
    -- difference is shown so the remaining value always reconciles.
    SELECT c.created_at, li.public_id || '#2', 'SALE_DIFFERENCE', 'SYSTEM',
           r.reserved_paise - COALESCE((SELECT SUM(x.consumed_amount_paise)
                                        FROM ledger.resale_capacity_consumptions x
                                        WHERE x.reservation_id = r.id), 0),
           li.public_id, p.title, NULL
    FROM ledger.resale_capacity_reservation_closures c
    JOIN ledger.resale_capacity_reservations r ON r.id = c.reservation_id
    JOIN core.listings li ON li.id = r.listing_id
    JOIN core.products p ON p.id = li.product_id
    WHERE r.user_id = :u AND c.kind = 'CONSUMED'
), running AS (
    SELECT ev.*, SUM(amount) OVER (ORDER BY at, k ROWS UNBOUNDED PRECEDING) AS remaining
    FROM ev WHERE amount <> 0
)
SELECT at, k, type, category, amount, ref, title, note, remaining FROM running
WHERE (CASE WHEN amount > 0 THEN 'INCOME' ELSE 'EXPENSE' END) = :side
  AND (:category = 'ALL' OR category = :category)
  AND (CAST(:after_at AS timestamptz) IS NULL
       OR (at, k) < (CAST(:after_at AS timestamptz), :after_k))
ORDER BY at DESC, k DESC
LIMIT :limit
"""

_DESCRIPTIONS: Final[dict[str, str]] = {
    "BUY": "Purchased {title}",
    "PURCHASE_REWARD": "Purchase reward · {title}",
    "SALE_REWARD": "Bonus for successful selling",
    "SALE_REWARD_REVERSED": "Selling bonus reversed",
    "COMMISSION": "Level-1 referral commission (reward, not cash)",
    "COMMISSION_REVERSED": "Referral commission reversed",
    "PROMOTIONAL_BONUS": PROMOTION_DESCRIPTION,
    "BONUS_LOCKED": "Promotional bonus locked while the account is restricted",
    "BONUS_UNLOCKED": "Promotional bonus unlocked",
    "BONUS_REVOKED": "Promotional bonus removed",
    "MILESTONE_REWARD": "Referral milestone reward",
    "OVERPAYMENT_CORRECTION": "Correction for an overpaid sale",
    "REFUND_CORRECTION": "Refund correction",
    "CAPACITY_CORRECTION": "Selling-capacity correction",
    "LISTED": "Listed for sale · {title}",
    "LISTING_RETURNED": "Listing returned · {title}",
    "SALE_DIFFERENCE": "Sale settlement difference · {title}",
}


def _describe(kind: str, title: str | None, note: str | None = None) -> str:
    if note:  # D-153: SUPER_ADMIN's message for this balance update
        return f"Update from STrading: {note}"
    return _DESCRIPTIONS.get(kind, "Selling-capacity entry").format(title=title or "your item")


def _signed(amount_paise: int) -> str:
    display = money_out(abs(amount_paise)).display
    return f"+{display}" if amount_paise > 0 else f"-{display}"


async def balance_record(
    session: AsyncSession,
    auth: AuthContext,
    *,
    side: RecordSide,
    category: RecordCategory,
    cursor: str | None,
    limit: int,
) -> BalanceRecordOut:
    """One tab and chip of the caller's Balance Record, newest first."""
    return await balance_record_for(
        session, auth.user_id, side=side, category=category, cursor=cursor, limit=limit
    )


async def balance_record_for(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    side: RecordSide,
    category: RecordCategory,
    cursor: str | None,
    limit: int,
) -> BalanceRecordOut:
    """One tab and chip of one user's Balance Record: the same view for the user (above) and,
    on the admin API, for staff (P10, A-002). Method 2 overrides are never rows here."""
    if category not in CATEGORIES[side]:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            details=[ErrorDetail(loc="query.category", type="not_in_tab")],
        )
    after_at, after_k = (None, "")
    if cursor is not None:
        after_at, after_k = cursor_datetime(cursor, _SORT)
    rows = (
        await session.execute(
            text(_EVENTS),
            {
                "u": user_id,
                "side": side,
                "category": category,
                "after_at": after_at,
                "after_k": after_k,
                "limit": limit + 1,
            },
        )
    ).all()
    shown = await capacity.effective_capacity_model(session) == capacity.POOLED
    page = rows[:limit]
    return BalanceRecordOut(
        side=side,
        category=category,
        remaining_shown=shown,
        remaining_label=REMAINING_LABEL,
        items=[
            BalanceRecordEventOut(
                event_id=row.k,
                type=row.type,
                category=row.category,
                description=_describe(row.type, row.title, row.note),
                reference=row.ref,
                amount=money_out(int(row.amount)),
                signed_amount=_signed(int(row.amount)),
                occurred_at=row.at,
                remaining_selling_capacity=money_out(int(row.remaining)) if shown else None,
            )
            for row in page
        ],
        next_cursor=encode_cursor(_SORT, page[-1].at, page[-1].k) if len(rows) > limit else None,
    )
