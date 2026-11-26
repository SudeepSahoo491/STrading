"""The resale-capacity ledger: model selection, availability, reservations, FIFO consumption
and lot issuance (PDF §12, §52, §54, §77, §78; D-015, D-049, owner P5 instructions).

**Never a wallet.** Capacity is an internal pricing entitlement. Users only ever see "You can
currently list this product up to ₹X" (§12, §79); nothing here is shown as a balance.

**Model selection (never silent).** ``resale_capacity.model`` is read as configured:

* ``POOLED`` (the intended V1 model) applies only while ``FEATURE_FLAG_POOLED_RESALE_CAPACITY``
  is on, and the flag stays off in production until legal approval (§12). ``POOLED`` with the
  flag off gives **no** capacity (fail closed); it never falls back to ``ITEM_BOUND``.
* ``ITEM_BOUND`` is the explicit alternative: a RESALE listing is bounded by the lot of the
  licence being resold. An ORIGINAL product was never purchased, so it has no lot and no
  capacity under ``ITEM_BOUND`` (fail closed; D-049 item 1, owner P5 rule H).
* A missing or unknown value gives no capacity.

**Concurrency.** Every read-then-write on one user's capacity runs under a transaction-scoped
advisory lock on that user (the same pattern as runtime configuration), so concurrent
publications can never reserve more than is available. Lock order is always listing row →
capacity scope.

**Append-only.** Lots never change; a reservation ends with a separate closure row, unique
per reservation; consumptions and adjustments are inserted, never updated. Remaining capacity
is derived by ``ledger.resale_capacity_lot_balances``.

**Admin adjustments (owner, D-054).** An adjustment tied to a lot changes that lot. One not
tied to a lot changes the user's *pool credit*, which may be negative: a deduction can leave
the user's total at zero or below, the deficit is **never clamped** in the ledger, and later
eligible purchases offset it simply because every figure is a sum. Only the usable listing
ceiling is floored at zero. A positive pool credit is consumable: a pooled sale takes the
lots first (FIFO), then the credit (a consumption row without a lot).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.core.ids import new_public_id, uuid7
from strading.db.models.capacity import (
    CapacityAdjustment,
    CapacityConsumption,
    CapacityLot,
    CapacityReservation,
    CapacityReservationClosure,
)
from strading.db.models.products import LIVE_PRODUCT_STATUSES
from strading.db.public_ids import insert_with_public_id
from strading.ops.outbox import enqueue_event
from strading.runtime_config import (
    CAPACITY_MODEL_KEY,
    POOLED_CAPACITY_FLAG,
    get_flag,
    get_remote_config,
)

logger = logging.getLogger(__name__)

CapacityModel = Literal["ITEM_BOUND", "POOLED"]
POOLED: Final = "POOLED"
ITEM_BOUND: Final = "ITEM_BOUND"


class CapacityError(Exception):
    """A ledger rule failed (e.g. nothing to consume). Callers map it to an API error."""


# ---- model selection ----------------------------------------------------------------------
async def effective_capacity_model(session: AsyncSession) -> CapacityModel | None:
    """The configured model, or ``None`` when no capacity may be granted (fail closed)."""
    model = await get_remote_config(session, CAPACITY_MODEL_KEY)
    if model == POOLED:
        if await get_flag(session, POOLED_CAPACITY_FLAG):
            return POOLED
        # P2 forbids this combination; if it appears anyway, grant nothing.
        logger.error("pooled_capacity_without_flag")
        return None
    if model == ITEM_BOUND:
        return ITEM_BOUND
    logger.error("capacity_model_unavailable")
    return None


async def lock_capacity_scope(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"capacity:{user_id}"},
    )


# ---- FIFO allocation (pure) ----------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Allocation:
    lot_id: uuid.UUID | None  # None: the user's pool credit (D-054)
    amount_paise: int


def allocate_fifo(
    amount_paise: int, lots: Sequence[tuple[uuid.UUID | None, int]]
) -> list[Allocation]:
    """Take ``amount_paise`` from ``lots`` in the given order (oldest first, §12).

    ``lots`` are ``(lot_id, remaining_paise)``, already in deterministic FIFO order; a last
    entry with ``lot_id=None`` is the pool credit. Entries with nothing remaining (or a
    deficit) are skipped. Raises ``CapacityError`` if they cannot cover it."""
    allocations, shortfall = allocate_with_shortfall(amount_paise, lots)
    if shortfall:
        raise CapacityError("Not enough capacity to cover the sale.")
    return allocations


def allocate_with_shortfall(
    amount_paise: int, lots: Sequence[tuple[uuid.UUID | None, int]]
) -> tuple[list[Allocation], int]:
    """Like ``allocate_fifo``, but returns what the sources could not cover instead of
    raising. Used when a sale must complete although the seller is over-committed (D-054)."""
    if amount_paise <= 0:
        raise CapacityError("The amount must be positive.")
    allocations: list[Allocation] = []
    outstanding = amount_paise
    for lot_id, remaining in lots:
        if outstanding == 0:
            break
        if remaining <= 0:
            continue
        take = min(remaining, outstanding)
        allocations.append(Allocation(lot_id, take))
        outstanding -= take
    return allocations, outstanding


# ---- availability ----------------------------------------------------------------------------
# The pool credit: admin adjustments not tied to a lot, plus the total of any secret SUPER_ADMIN
# overrides (D-080 item 3: only the total is readable, through a trusted function), minus what
# sales took from it. It may be negative (a deficit carried forward, D-054). Both queries spell
# it out in full.
_CREDIT = text(
    """
    SELECT
      COALESCE((SELECT SUM(amount_paise) FROM ledger.resale_capacity_adjustments
                WHERE user_id = :u AND lot_id IS NULL), 0)
      + ledger.capacity_override_total(:u)
      - COALESCE((SELECT SUM(consumed_amount_paise) FROM ledger.resale_capacity_consumptions
                  WHERE user_id = :u AND lot_id IS NULL), 0) AS credit
    """
)
_POOLED_AVAILABLE = text(
    """
    SELECT
      COALESCE((SELECT SUM(remaining_paise) FROM ledger.resale_capacity_lot_balances
                WHERE user_id = :u), 0)
      + COALESCE((SELECT SUM(amount_paise) FROM ledger.resale_capacity_adjustments
                  WHERE user_id = :u AND lot_id IS NULL), 0)
      + ledger.capacity_override_total(:u)
      - COALESCE((SELECT SUM(consumed_amount_paise) FROM ledger.resale_capacity_consumptions
                  WHERE user_id = :u AND lot_id IS NULL), 0)
      - COALESCE((SELECT SUM(r.reserved_paise) FROM ledger.resale_capacity_reservations r
                  WHERE r.user_id = :u AND NOT EXISTS (
                      SELECT 1 FROM ledger.resale_capacity_reservation_closures c
                      WHERE c.reservation_id = r.id)), 0) AS available
    """
)
_LOT_FOR_LICENCE = text(
    """
    SELECT b.lot_id, b.remaining_paise
      - COALESCE((SELECT SUM(r.reserved_paise) FROM ledger.resale_capacity_reservations r
                  WHERE r.lot_id = b.lot_id AND NOT EXISTS (
                      SELECT 1 FROM ledger.resale_capacity_reservation_closures c
                      WHERE c.reservation_id = r.id)), 0) AS available
    FROM ledger.resale_capacity_lot_balances b
    WHERE b.user_id = :u AND b.source_license_id = :licence
    """
)
_FIFO_LOTS = text(
    """
    SELECT lot_id, remaining_paise FROM ledger.resale_capacity_lot_balances
    WHERE user_id = :u AND remaining_paise > 0
    ORDER BY created_at, lot_id
    """
)


async def pooled_total(session: AsyncSession, user_id: uuid.UUID) -> int:
    """The user's derived total, which may be negative after an admin deduction (D-054)."""
    value: int = (await session.execute(_POOLED_AVAILABLE, {"u": user_id})).scalar_one()
    return int(value)


async def recorded_total(session: AsyncSession, user_id: uuid.UUID) -> int:
    """The total from recorded events only: ``pooled_total`` without the private SUPER_ADMIN
    overrides (owner D-084). Ordinary histories, the Balance Record and every Method 1
    adjustment's before and after values use it, so a private override never shows there."""
    value: int = (
        await session.execute(text("SELECT ledger.capacity_override_total(:u)"), {"u": user_id})
    ).scalar_one()
    return await pooled_total(session, user_id) - int(value)


async def pooled_available(session: AsyncSession, user_id: uuid.UUID) -> int:
    """What may still be reserved: the total, floored at zero (a deficit is not a ceiling)."""
    return max(await pooled_total(session, user_id), 0)


@dataclass(frozen=True, slots=True)
class CapacityQuote:
    """What one listing may reserve. ``available_paise`` is 0 when nothing may be granted."""

    model: CapacityModel | None
    available_paise: int
    lot_id: uuid.UUID | None = None


async def quote(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    listing_type: str,
    source_license_id: uuid.UUID | None,
) -> CapacityQuote:
    """The server-side capacity for one listing (D-049 items 1 and 12; owner rule H)."""
    model = await effective_capacity_model(session)
    if model is None:
        return CapacityQuote(None, 0)
    pooled = await pooled_available(session, user_id)
    if model == POOLED:
        return CapacityQuote(POOLED, pooled)
    if listing_type != "RESALE" or source_license_id is None:
        return CapacityQuote(ITEM_BOUND, 0)
    row = (
        await session.execute(_LOT_FOR_LICENCE, {"u": user_id, "licence": source_license_id})
    ).one_or_none()
    if row is None:
        return CapacityQuote(ITEM_BOUND, 0)
    # Also capped by the user's overall availability, so capacity reserved under another
    # model (after a configuration change) can never be counted twice.
    return CapacityQuote(ITEM_BOUND, max(min(int(row.available), pooled), 0), row.lot_id)


# ---- reservations ------------------------------------------------------------------------
async def reserve(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    listing_id: uuid.UUID,
    capacity: CapacityQuote,
    amount_paise: int,
) -> uuid.UUID:
    """Reserve ``amount_paise`` for a listing. The caller holds the capacity-scope lock and
    has checked ``amount_paise <= capacity.available_paise`` in the same transaction."""
    if capacity.model is None or amount_paise <= 0 or amount_paise > capacity.available_paise:
        raise CapacityError("Not enough capacity to reserve.")
    reservation_id = uuid7()
    await session.execute(
        pg_insert(CapacityReservation).values(
            id=reservation_id,
            user_id=user_id,
            listing_id=listing_id,
            lot_id=capacity.lot_id if capacity.model == ITEM_BOUND else None,
            capacity_model=capacity.model,
            reserved_paise=amount_paise,
        )
    )
    return reservation_id


_ACTIVE_RESERVATION = text(
    """
    SELECT r.id, r.user_id, r.lot_id, r.capacity_model, r.reserved_paise
    FROM ledger.resale_capacity_reservations r
    WHERE r.listing_id = :listing AND NOT EXISTS (
        SELECT 1 FROM ledger.resale_capacity_reservation_closures c WHERE c.reservation_id = r.id)
    """
)


async def release(session: AsyncSession, *, listing_id: uuid.UUID, reason: str) -> bool:
    """Release the listing's active reservation, if any. Returns whether one was released."""
    row = (await session.execute(_ACTIVE_RESERVATION, {"listing": listing_id})).one_or_none()
    if row is None:
        return False
    await session.execute(
        pg_insert(CapacityReservationClosure).values(
            id=uuid7(), reservation_id=row.id, kind="RELEASED", reason=reason
        )
    )
    return True


async def consume(
    session: AsyncSession, *, listing_id: uuid.UUID, sale_order_id: uuid.UUID
) -> list[Allocation]:
    """Consume the listing's reservation for a verified sale (called by P6 finalization).

    POOLED takes the reserved amount from the seller's lots, oldest first (§12), then from a
    positive pool credit; ITEM_BOUND takes it from the lot of the licence being resold. The
    caller holds the listing row lock; this takes the capacity-scope lock itself.

    **Over-commitment (owner, D-054).** If capacity fell after the listing was published (an
    admin deduction, a correction), the sources may not cover the sale. The sale still
    completes: the uncovered part is recorded as a consumption without a lot, which makes the
    seller's pool credit negative, so the extra value is deducted automatically and later
    eligible purchases offset it. The deficit is audited and announced on the outbox
    (``capacity.deficit_recorded``) for staff review."""
    row = (await session.execute(_ACTIVE_RESERVATION, {"listing": listing_id})).one_or_none()
    if row is None:
        raise CapacityError("The listing has no active capacity reservation.")
    await lock_capacity_scope(session, row.user_id)
    amount = int(row.reserved_paise)
    if row.capacity_model == ITEM_BOUND:
        remaining: int = (
            await session.execute(
                text(
                    "SELECT remaining_paise FROM ledger.resale_capacity_lot_balances "
                    "WHERE lot_id = :lot"
                ),
                {"lot": row.lot_id},
            )
        ).scalar_one()
        sources: list[tuple[uuid.UUID | None, int]] = [(row.lot_id, int(remaining))]
    else:
        lots = (await session.execute(_FIFO_LOTS, {"u": row.user_id})).all()
        credit = int((await session.execute(_CREDIT, {"u": row.user_id})).scalar_one())
        sources = [(lot.lot_id, int(lot.remaining_paise)) for lot in lots]
        sources.append((None, credit))  # lots first (FIFO), then the pool credit (D-054)
    allocations, shortfall = allocate_with_shortfall(amount, sources)
    if shortfall:
        # Over-committed: the extra value becomes a deficit on the pool credit (D-054).
        credit_part = sum(a.amount_paise for a in allocations if a.lot_id is None)
        allocations = [a for a in allocations if a.lot_id is not None]
        allocations.append(Allocation(None, credit_part + shortfall))
    for allocation in allocations:
        await session.execute(
            pg_insert(CapacityConsumption).values(
                id=uuid7(),
                user_id=row.user_id,
                sale_order_id=sale_order_id,
                listing_id=listing_id,
                lot_id=allocation.lot_id,
                reservation_id=row.id,
                consumed_amount_paise=allocation.amount_paise,
            )
        )
    await session.execute(
        pg_insert(CapacityReservationClosure).values(
            id=uuid7(),
            reservation_id=row.id,
            kind="CONSUMED",
            reason="SALE_COMPLETED",
            sale_order_id=sale_order_id,
        )
    )
    if shortfall:
        await _flag_deficit(
            session,
            user_id=row.user_id,
            amount_paise=shortfall,
            cause="SALE_OVER_COMMITTED",
            reference=str(sale_order_id),
        )
    return allocations


async def _flag_deficit(
    session: AsyncSession, *, user_id: uuid.UUID, amount_paise: int, cause: str, reference: str
) -> None:
    """Audit and announce a deficit so staff see it (identified automatically, D-054)."""
    public_id: str = (
        await session.execute(
            text("SELECT public_id FROM core.users WHERE id = :u"), {"u": user_id}
        )
    ).scalar_one()
    await enqueue_event(
        session,
        aggregate_type="capacity",
        aggregate_id=public_id,
        event_type="capacity.deficit_recorded",
        payload={"user_id": public_id, "amount_paise": amount_paise, "cause": cause},
    )
    await record_audit(
        session,
        actor=Actor.system("capacity"),
        action="capacity.deficit_recorded",
        resource_type="capacity",
        resource_id=public_id,
        after={"amount_paise": amount_paise, "cause": cause, "reference": reference},
    )


# ---- monitoring and automatic deductions (D-054) ---------------------------------------------
@dataclass(frozen=True, slots=True)
class CapacityPosition:
    """A user's capacity at a glance, for staff and for automatic checks (never shown as a
    balance to the user, §79). ``total_paise`` may be negative; ``over_committed_paise`` is how
    much of the active reservations is no longer backed by capacity."""

    total_paise: int
    reserved_paise: int
    over_committed_paise: int


_RESERVED = text(
    """
    SELECT COALESCE(SUM(r.reserved_paise), 0) FROM ledger.resale_capacity_reservations r
    WHERE r.user_id = :u AND NOT EXISTS (
        SELECT 1 FROM ledger.resale_capacity_reservation_closures c WHERE c.reservation_id = r.id)
    """
)


async def position(session: AsyncSession, user_id: uuid.UUID) -> CapacityPosition:
    total = await pooled_total(session, user_id)
    reserved = int((await session.execute(_RESERVED, {"u": user_id})).scalar_one())
    return CapacityPosition(total, reserved, max(0, min(reserved, -total)))


AdjustmentSource = Literal[
    "SELLER_OVERPAYMENT",
    "PURCHASE_PRICE",
    "PURCHASE_REWARD",
    "SELLER_SALE_REWARD",
    "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION",
    "REFERRAL_COMMISSION_REVERSAL",
    "PROMOTIONAL_BONUS",
    "PROMOTIONAL_BONUS_LOCK",
    "PROMOTIONAL_BONUS_UNLOCK",
    "PROMOTIONAL_BONUS_REVOCATION",
]
# The first-1000 promotional bonus (D-070, D-073): the grant (+), a lock while the account is
# temporarily restricted (-), the unlock (+) and the permanent revocation (-). A database guard
# ties each entry to its grant or grant event, with the exact amount and user.
PromotionSource = Literal[
    "PROMOTIONAL_BONUS",
    "PROMOTIONAL_BONUS_LOCK",
    "PROMOTIONAL_BONUS_UNLOCK",
    "PROMOTIONAL_BONUS_REVOCATION",
]
# Capacity credits (D-065): value that is not a purchase lot but still feeds the user's resale
# capacity (§12 as clarified by the owner): the seller's ₹5 sale reward (P6) and confirmed
# referral commission (P7). Each is a positive pool credit, once per source; its reversal is a
# separate negative entry, once, that negates it exactly (a database guard checks both).
# D-147 (owner 2026-11-22): a completed purchase without a resale right still adds its purchase
# REWARD (never its price) as a credit; a refund reverses it only through a staff capacity
# correction, as for a lot (D-078 item 2), so it has no automatic reversal.
# D-150 (owner 2026-11-22, amending D-147): such a purchase also adds its PRICE, as a separate
# ``PURCHASE_PRICE`` credit, so the buyer gains price + reward exactly as a lot would give.
CreditSource = Literal[
    "SELLER_SALE_REWARD", "REFERRAL_COMMISSION", "PURCHASE_PRICE", "PURCHASE_REWARD"
]
_REVERSAL_OF: Final[dict[str, AdjustmentSource]] = {
    "SELLER_SALE_REWARD": "SELLER_SALE_REWARD_REVERSAL",
    "REFERRAL_COMMISSION": "REFERRAL_COMMISSION_REVERSAL",
}


async def _insert_system_adjustment(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    amount_paise: int,
    source: AdjustmentSource,
    source_ref: uuid.UUID,
    reason: str,
) -> str | None:
    """Insert one SYSTEM pool-credit adjustment; ``None`` when this source already has one."""
    inserted: str | None = (
        await session.execute(
            pg_insert(CapacityAdjustment)
            .values(
                id=uuid7(),
                public_id=new_public_id("ADJ"),
                user_id=user_id,
                amount_paise=amount_paise,
                adjustment_kind="DELTA",
                reason=reason,
                actor_type="SYSTEM",
                source_type=source,
                source_ref=source_ref,
            )
            .on_conflict_do_nothing(
                index_elements=["source_type", "source_ref"],
                index_where=text("source_type IS NOT NULL"),
            )
            .returning(CapacityAdjustment.public_id)
        )
    ).scalar_one_or_none()
    return inserted


async def credit_capacity(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    source: CreditSource,
    source_ref: uuid.UUID,
    amount_paise: int,
    reason: str,
) -> str | None:
    """Add a capacity credit (D-065). Callers pass only authoritative, final values: P6
    finalization for the seller's ₹5 of a ``COMPLETED`` order (``source_ref`` = the order), P7
    for a ``CONFIRMED`` commission (``source_ref`` = the commission). Idempotent: a repeated call
    for the same source changes nothing and returns ``None``. Under ``ITEM_BOUND`` a credit is
    recorded but raises no licence's ceiling; it counts once ``POOLED`` applies."""
    if amount_paise <= 0:
        raise CapacityError("A capacity credit must be positive.")
    await lock_capacity_scope(session, user_id)
    inserted = await _insert_system_adjustment(
        session,
        user_id=user_id,
        amount_paise=amount_paise,
        source=source,
        source_ref=source_ref,
        reason=reason.strip() or source,
    )
    if inserted is not None:
        await record_audit(
            session,
            actor=Actor.system("capacity"),
            action="capacity.credit_recorded",
            resource_type="capacity_adjustment",
            resource_id=inserted,
            after={"source": source, "source_ref": str(source_ref), "amount_paise": amount_paise},
        )
    return inserted


async def reverse_capacity_credit(
    session: AsyncSession, *, source: CreditSource, source_ref: uuid.UUID, reason: str
) -> str | None:
    """Reverse a capacity credit with a compensating entry (D-065; §21 "create reversal
    entries", never a mutation). Returns ``None`` when there is no credit to reverse (for
    example a commission cancelled before it was confirmed) or it was already reversed. The
    reversal may leave a deficit, which carries forward and is flagged (D-054)."""
    credited = (
        await session.execute(
            select(CapacityAdjustment.user_id, CapacityAdjustment.amount_paise).where(
                CapacityAdjustment.source_type == source,
                CapacityAdjustment.source_ref == source_ref,
            )
        )
    ).one_or_none()
    if credited is None:
        return None
    await lock_capacity_scope(session, credited.user_id)
    reversal = _REVERSAL_OF[source]
    inserted = await _insert_system_adjustment(
        session,
        user_id=credited.user_id,
        amount_paise=-credited.amount_paise,
        source=reversal,
        source_ref=source_ref,
        reason=reason.strip() or reversal,
    )
    if inserted is None:
        return None
    await record_audit(
        session,
        actor=Actor.system("capacity"),
        action="capacity.credit_reversed",
        resource_type="capacity_adjustment",
        resource_id=inserted,
        after={
            "source": reversal,
            "source_ref": str(source_ref),
            "amount_paise": -credited.amount_paise,
        },
    )
    after = await position(session, credited.user_id)
    if after.total_paise < 0:
        await _flag_deficit(
            session,
            user_id=credited.user_id,
            amount_paise=-after.total_paise,
            cause=reversal,
            reference=str(source_ref),
        )
    return inserted


async def record_promotion_entry(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    source: PromotionSource,
    source_ref: uuid.UUID,
    amount_paise: int,
    reason: str,
    flag_deficit: bool = False,
) -> str | None:
    """Record one promotional capacity entry (D-070, D-073). Only ``strading.promotions``
    calls this, with the grant (``PROMOTIONAL_BONUS``) or the grant event (the others) as
    ``source_ref``. Idempotent per source. Like every pool credit it counts only under
    ``POOLED``; under ``ITEM_BOUND`` it is recorded and raises no licence's ceiling. A removal
    may leave a deficit, which carries forward (D-054) and is flagged when asked."""
    await lock_capacity_scope(session, user_id)
    inserted = await _insert_system_adjustment(
        session,
        user_id=user_id,
        amount_paise=amount_paise,
        source=source,
        source_ref=source_ref,
        reason=reason.strip() or source,
    )
    if inserted is None:
        return None
    await record_audit(
        session,
        actor=Actor.system("capacity"),
        action="capacity.promotion_entry_recorded",
        resource_type="capacity_adjustment",
        resource_id=inserted,
        after={"source": source, "source_ref": str(source_ref), "amount_paise": amount_paise},
    )
    if flag_deficit:
        after = await position(session, user_id)
        if after.total_paise < 0:
            await _flag_deficit(
                session,
                user_id=user_id,
                amount_paise=-after.total_paise,
                cause=source,
                reference=str(source_ref),
            )
    return inserted


async def deduct_seller_overpayment(
    session: AsyncSession,
    *,
    seller_user_id: uuid.UUID,
    order_id: uuid.UUID,
    overpaid_paise: int,
    reason: str,
) -> str | None:
    """Deduct from the seller's capacity the extra money they received for an order (D-054).
    **No automatic caller (owner, D-066):** an over- or underpayment is never adjusted
    automatically; this stays available only for a staff-initiated correction (P10). Recorded
    once per order (a unique source index): a repeated call changes nothing and returns
    ``None``. The deduction may leave a deficit, which carries forward."""
    if overpaid_paise <= 0:
        raise CapacityError("An overpayment must be positive.")
    await lock_capacity_scope(session, seller_user_id)
    public_id = new_public_id("ADJ")
    inserted = (
        await session.execute(
            pg_insert(CapacityAdjustment)
            .values(
                id=uuid7(),
                public_id=public_id,
                user_id=seller_user_id,
                amount_paise=-overpaid_paise,
                adjustment_kind="DELTA",
                reason=reason.strip() or "Seller overpayment",
                actor_type="SYSTEM",
                source_type="SELLER_OVERPAYMENT",
                source_ref=order_id,
            )
            .on_conflict_do_nothing(
                index_elements=["source_type", "source_ref"],
                index_where=text("source_type IS NOT NULL"),
            )
            .returning(CapacityAdjustment.public_id)
        )
    ).scalar_one_or_none()
    if inserted is None:
        return None
    await record_audit(
        session,
        actor=Actor.system("capacity"),
        action="capacity.overpayment_deducted",
        resource_type="capacity_adjustment",
        resource_id=inserted,
        after={"amount_paise": -overpaid_paise, "order_id": str(order_id)},
    )
    after = await position(session, seller_user_id)
    if after.total_paise < 0:
        await _flag_deficit(
            session,
            user_id=seller_user_id,
            amount_paise=-after.total_paise,
            cause="SELLER_OVERPAYMENT",
            reference=str(order_id),
        )
    return inserted


# ---- lot issuance (the P6 finalization interface) -----------------------------------------
LotIneligibility = Literal[
    "ORDER_NOT_COMPLETED",
    "LICENCE_NOT_FOUND",
    "LICENCE_NOT_ACTIVE",
    "NO_RESALE_PERMISSION",
    "PRODUCT_RESTRICTED",
    "ACCOUNT_RESTRICTED",
]


@dataclass(frozen=True, slots=True)
class LotEligibility:
    eligible: bool
    reasons: tuple[LotIneligibility, ...]


def lot_eligibility(
    *,
    order_status: str,
    licence_found: bool,
    licence_status: str | None,
    resale_allowed: bool | None,
    product_status: str | None,
    buyer_status: str | None,
) -> LotEligibility:
    """The capacity-lot eligibility contract (owner, D-049 item 13), all four conditions:

    1. the purchase is ``COMPLETED``;
    2. an active platform licence was issued for it;
    3. that licence carries a resale permission;
    4. no disqualifying product, licence or account restriction applies.

    A purchase alone never creates resale rights (§0A, §6)."""
    reasons: list[LotIneligibility] = []
    if order_status != "COMPLETED":
        reasons.append("ORDER_NOT_COMPLETED")
    if not licence_found:
        reasons.append("LICENCE_NOT_FOUND")
    else:
        if licence_status != "ACTIVE":
            reasons.append("LICENCE_NOT_ACTIVE")
        if resale_allowed is not True:
            reasons.append("NO_RESALE_PERMISSION")
    if product_status not in LIVE_PRODUCT_STATUSES:  # D-156: a retired product still counts
        reasons.append("PRODUCT_RESTRICTED")
    if buyer_status != "ACTIVE":
        reasons.append("ACCOUNT_RESTRICTED")
    return LotEligibility(not reasons, tuple(reasons))


@dataclass(frozen=True, slots=True)
class CompletedPurchase:
    """Facts only the P6 finalization transaction can supply: the order, its authoritative
    amount and the authoritative reward recorded for it (D-007, D-040)."""

    order_id: uuid.UUID
    order_status: str
    buyer_user_id: uuid.UUID
    license_id: uuid.UUID
    purchase_amount_paise: int
    reward_paise: int
    reward_policy_version: int | None = None


_PURCHASE_FACTS = text(
    """
    SELECT l.status AS licence_status, l.resale_allowed, p.status AS product_status,
           u.status AS buyer_status
    FROM core.licenses l
    JOIN core.products p ON p.id = l.product_id
    JOIN core.users u ON u.id = l.grantee_user_id
    WHERE l.id = :licence AND l.grantee_user_id = :buyer AND l.original_order_id = :order
    """
)


async def issue_lot_for_completed_purchase(
    session: AsyncSession, purchase: CompletedPurchase, *, actor: Actor
) -> str | None:
    """Create the purchase's capacity lot if it is eligible; ``None`` if it is not.

    **Only the P6 finalization transaction may call this**, after the order is verified and
    completed. P5 has no caller. The licence facts are read from the database, never taken
    from the caller; ``UNIQUE(source_order_id)`` makes a repeated call fail, never double."""
    if purchase.purchase_amount_paise <= 0 or purchase.reward_paise < 0:
        raise CapacityError("Purchase amounts must be positive.")
    facts = (
        await session.execute(
            _PURCHASE_FACTS,
            {
                "licence": purchase.license_id,
                "buyer": purchase.buyer_user_id,
                "order": purchase.order_id,
            },
        )
    ).one_or_none()
    eligibility = lot_eligibility(
        order_status=purchase.order_status,
        licence_found=facts is not None,
        licence_status=None if facts is None else facts.licence_status,
        resale_allowed=None if facts is None else facts.resale_allowed,
        product_status=None if facts is None else facts.product_status,
        buyer_status=None if facts is None else facts.buyer_status,
    )
    if not eligibility.eligible:
        logger.info("capacity_lot_not_eligible", extra={"reasons": list(eligibility.reasons)})
        return None
    total = purchase.purchase_amount_paise + purchase.reward_paise
    lot_public_id = await insert_with_public_id(
        session,
        "LOT",
        lambda pid: pg_insert(CapacityLot).values(
            id=uuid7(),
            public_id=pid,
            user_id=purchase.buyer_user_id,
            source_order_id=purchase.order_id,
            source_license_id=purchase.license_id,
            principal_value_paise=purchase.purchase_amount_paise,
            reward_value_paise=purchase.reward_paise,
            total_capacity_paise=total,
            reward_policy_version=purchase.reward_policy_version,
        ),
        constraint="uq_resale_capacity_lots_public_id",
    )
    await record_audit(
        session,
        actor=actor,
        action="capacity.lot_issued",
        resource_type="capacity_lot",
        resource_id=lot_public_id,
        after={
            "principal_paise": purchase.purchase_amount_paise,
            "reward_paise": purchase.reward_paise,
            "total_paise": total,
        },
    )
    return lot_public_id
