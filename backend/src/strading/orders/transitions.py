"""Write one order transition with its history, settlement mirror, audit and outbox event.

Every status change of an order goes through ``move_order``, inside the caller's transaction
and with the order row already locked (``SELECT … FOR UPDATE``):

* the D-055 table is checked first (and again by the database trigger);
* ``order_status_history`` gets an append-only row (§56: auditable transitions);
* the settlement follows the order per D-061 (a frozen settlement does not follow the order's
  progress; it ends only with the order or through the §56 transaction);
* an audit entry and a ``order.status_changed`` outbox event are written.

``freeze_settlement`` freezes the seller's settlement without changing the order (the 12-hour
seller timeout, D-056).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from strading.audit.writer import Actor, record_audit
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import uuid7
from strading.core.request_context import get_request_id
from strading.db.models.orders import Order, OrderStatusHistory
from strading.db.models.rewards import Settlement, SettlementEvent
from strading.ops.outbox import enqueue_event
from strading.orders.state import can_transition, settlement_can_transition, settlement_target


def actor_label(actor: Actor) -> str:
    return (actor.actor_id or actor.actor_type)[:64]


async def lock_order(session: AsyncSession, order_id: uuid.UUID) -> Order:
    order = (
        await session.execute(select(Order).where(Order.id == order_id).with_for_update())
    ).scalar_one_or_none()
    if order is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return order


async def add_history(
    session: AsyncSession,
    order_id: uuid.UUID,
    *,
    from_status: str | None,
    to_status: str,
    actor: Actor,
    reason: str,
) -> None:
    await session.execute(
        pg_insert(OrderStatusHistory).values(
            id=uuid7(),
            order_id=order_id,
            from_status=from_status,
            to_status=to_status,
            actor_type=actor.actor_type,
            actor_id=actor.actor_id,
            reason=reason[:64],
            request_id=get_request_id(),
        )
    )


async def set_settlement(
    session: AsyncSession,
    order_id: uuid.UUID,
    target: str,
    *,
    actor: Actor,
    reason: str,
    case_id: uuid.UUID | None = None,
) -> str | None:
    """Move the order's settlement to ``target`` if the D-061 table allows it. Returns the
    previous status, or ``None`` when nothing changed."""
    settlement = (
        await session.execute(
            select(Settlement.id, Settlement.status)
            .where(Settlement.order_id == order_id)
            .with_for_update()
        )
    ).one()
    if settlement.status == target or not settlement_can_transition(settlement.status, target):
        return None
    await session.execute(
        update(Settlement)
        .where(Settlement.id == settlement.id)
        .values(status=target, updated_at=func.now())
    )
    await session.execute(
        pg_insert(SettlementEvent).values(
            id=uuid7(),
            settlement_id=settlement.id,
            from_status=settlement.status,
            to_status=target,
            reason=reason[:64],
            actor=actor_label(actor),
            case_id=case_id,
        )
    )
    return str(settlement.status)


async def _mirror_settlement(
    session: AsyncSession, order_id: uuid.UUID, order_status: str, *, actor: Actor, reason: str
) -> None:
    current = (
        await session.execute(select(Settlement.status).where(Settlement.order_id == order_id))
    ).scalar_one()
    target = settlement_target(order_status, current)
    if target is not None:
        await set_settlement(session, order_id, target, actor=actor, reason=reason)


async def move_order(
    session: AsyncSession,
    order: Order,
    target: str,
    *,
    actor: Actor,
    reason: str,
    values: dict[str, Any] | None = None,
    mirror_settlement: bool = True,
    history_from: str | None = None,
) -> None:
    """Move a locked order to ``target``. Raises ``CONFLICT_STATE`` if D-055 forbids it.

    ``history_from`` overrides the history row's source state: finalization records
    ``… → VERIFIED`` and then ``VERIFIED → COMPLETED`` (D-055)."""
    if not can_transition(order.status, target, frozen_from=order.frozen_from_status):
        raise AppError(ErrorCode.CONFLICT_STATE, "This order cannot change to that state now.")
    changes: dict[str, Any] = {"status": target, "updated_at": func.now(), **(values or {})}
    if target == "FROZEN":
        changes["frozen_from_status"] = order.status
    elif order.status == "FROZEN":
        changes["frozen_from_status"] = None
    await session.execute(
        update(Order)
        .where(Order.id == order.id)
        .values(**changes)
        .execution_options(synchronize_session=False)
    )
    await add_history(
        session,
        order.id,
        from_status=history_from or order.status,
        to_status=target,
        actor=actor,
        reason=reason,
    )
    if mirror_settlement:
        await _mirror_settlement(session, order.id, target, actor=actor, reason=reason)
    await record_audit(
        session,
        actor=actor,
        action="order.status_changed",
        resource_type="order",
        resource_id=order.public_id,
        before={"status": order.status},
        after={"status": target, "reason": reason},
    )
    await enqueue_event(
        session,
        aggregate_type="order",
        aggregate_id=order.public_id,
        event_type="order.status_changed",
        payload={"order_id": order.public_id, "from": order.status, "to": target},
    )
    # Keep the in-memory row current without marking it dirty (no second UPDATE at flush).
    previous = order.status
    set_committed_value(order, "status", target)
    if target == "FROZEN":
        set_committed_value(order, "frozen_from_status", previous)
    elif previous == "FROZEN":
        set_committed_value(order, "frozen_from_status", None)


async def freeze_settlement(
    session: AsyncSession, order_id: uuid.UUID, *, actor: Actor, reason: str
) -> bool:
    """Freeze the seller's settlement without changing the order (§0A, §17; D-056)."""
    return await set_settlement(session, order_id, "FROZEN", actor=actor, reason=reason) is not None
