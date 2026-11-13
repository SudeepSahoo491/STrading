"""Generic append-only ledger base (PDF §52–§54, D-008).

Every value concept (rewards, resale capacity, commissions, settlements, behaviour points,
adjustments) gets its own ledger table built from ``LedgerEntryMixin``:

* rows are only ever inserted (GRANTs + ``sql_helpers.append_only_guard`` triggers);
* a correction is a **reversal**: a new row with the negated amount and ``reversal_of``
  pointing at the original. ``reversal_of`` is UNIQUE, so an entry is reversed at most once,
  even under concurrency;
* balances are derived (``sql_helpers.balance_view``), never stored as a mutable field.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Text, func, insert, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from strading.core.ids import uuid7

_NOT_COPIED = frozenset({"id", "created_at", "reversal_of", "reason"})


class LedgerError(Exception):
    """A ledger rule was violated (e.g. reversing twice). Callers map it to an API error."""


class LedgerEntryMixin:
    """Columns shared by every ledger. Subclasses add owner/type columns and a signed
    ``amount_paise`` (or ``amount_tenths`` for behaviour points)."""

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid7)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reason: Mapped[str | None] = mapped_column(Text)

    @declared_attr
    def reversal_of(cls) -> Mapped[uuid.UUID | None]:  # noqa: N805 - SQLAlchemy convention
        args = getattr(cls, "__table_args__", None)
        if isinstance(args, tuple) and args and isinstance(args[-1], dict):
            args = args[-1]
        schema = args.get("schema") if isinstance(args, dict) else None
        table = f"{schema}.{cls.__tablename__}" if schema else cls.__tablename__  # type: ignore[attr-defined]
        return mapped_column(UUID(as_uuid=True), ForeignKey(f"{table}.id"), unique=True)


async def reverse_entry(
    session: AsyncSession,
    model: type[Any],
    entry_id: uuid.UUID,
    *,
    reason: str,
    amount_attr: str = "amount_paise",
) -> uuid.UUID:
    """Insert the reversal of ``entry_id`` and return the new entry's ID."""
    if not reason.strip():
        raise LedgerError("A reversal needs a reason.")
    original: Any = (await session.execute(select(model).where(model.id == entry_id))).scalar_one()
    if original.reversal_of is not None:
        raise LedgerError("A reversal cannot itself be reversed; post a new entry instead.")

    values: dict[str, Any] = {
        column.key: getattr(original, column.key)
        for column in model.__table__.columns
        if column.key not in _NOT_COPIED
    }
    values[amount_attr] = -getattr(original, amount_attr)
    new_id = uuid7()
    values.update(id=new_id, reversal_of=entry_id, reason=reason)
    try:
        async with session.begin_nested():
            await session.execute(insert(model).values(**values))
    except IntegrityError as exc:
        raise LedgerError("This entry has already been reversed.") from exc
    return new_id
