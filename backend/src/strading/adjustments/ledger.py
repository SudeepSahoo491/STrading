"""The §37 adjustment record (owner decisions D-078; D-079).

Every refund reversal and every staff adjustment writes one append-only ``ledger.adjustments``
row next to the entry it makes in the target ledger (reward ledger, capacity adjustments,
commission events, licence status events, refund obligations). The row carries what §37
requires: the case or ticket, the reason, the old derived state, the adjustment value, the new
derived state, the staff actor and the time. History is never rewritten: a correction is
another adjustment.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.db.models.refunds import Adjustment
from strading.db.public_ids import insert_with_public_id


async def record_adjustment(  # noqa: PLR0913 - the §37 fields, all keyword-only
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    adjustment_type: str,
    amount_paise: int | None,
    case_ref: str | None,
    reason: str,
    staff_id: str,
    old: dict[str, Any],
    new: dict[str, Any],
    kind: str = "DELTA",
    refund_case_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
    target_table: str | None = None,
    target_ref: uuid.UUID | None = None,
) -> str:
    return await insert_with_public_id(
        session,
        "ADJ",
        lambda pid: pg_insert(Adjustment).values(
            id=uuid7(),
            public_id=pid,
            user_id=user_id,
            adjustment_type=adjustment_type,
            amount_paise=amount_paise,
            kind=kind,
            refund_case_id=refund_case_id,
            case_ref=case_ref,
            order_id=order_id,
            target_table=target_table,
            target_ref=target_ref,
            old_derived=old,
            new_derived=new,
            reason=reason,
            staff_id=staff_id,
        ),
        constraint="uq_adjustments_public_id",
    )
