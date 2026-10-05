"""Shared pieces of the admin routes: paging, public-ID resolution, the idempotency guard bound to
the staff principal, and common request models.

Every list is keyset-paged newest first (``created_at``, then ID) with an opaque cursor that
names its list, at most 100 rows a page. Every lookup goes through a validated public ID: a
malformed ID is ``404`` before any query, like the consumer API.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Annotated, Any, Final, overload

from fastapi import Path, Query, Request
from pydantic import Field
from sqlalchemy import BigInteger, Integer, Select, and_, or_, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from strading.admin_api.deps import staff_principal_id
from strading.core.envelope import ErrorEnvelope, MoneyOut, StrictModel, money_out
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id
from strading.core.pagination import cursor_datetime, encode_cursor, invalid_cursor
from strading.db.models.identity import User
from strading.ops.idempotency import IdempotencyGuard, idempotency

MAX_PAGE: Final = 100
PublicId = Annotated[str, Path(min_length=8, max_length=20)]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE)]
Cursor = Annotated[str | None, Query(max_length=256)]
Reason = Annotated[str, Field(min_length=1, max_length=2000)]
UserFilter = Annotated[str | None, Query(min_length=8, max_length=20)]
ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorEnvelope, "description": "Not signed in (admin session)."},
    403: {"model": ErrorEnvelope, "description": "Missing capability, CSRF or step-up."},
    404: {"model": ErrorEnvelope, "description": "Not found."},
    409: {"model": ErrorEnvelope, "description": "Not allowed in the current state."},
    429: {"model": ErrorEnvelope, "description": "Rate limited."},
}


class ReasonIn(StrictModel):
    reason: Reason


class Done(StrictModel):
    done: bool = True


@overload
def money(amount_paise: int) -> MoneyOut: ...
@overload
def money(amount_paise: None) -> None: ...
@overload
def money(amount_paise: int | None) -> MoneyOut | None: ...
def money(amount_paise: int | None) -> MoneyOut | None:
    return None if amount_paise is None else money_out(int(amount_paise))


def guard(endpoint: str) -> Callable[[Request], Awaitable[IdempotencyGuard]]:
    """The idempotency dependency for a money, entitlement or evidence action (§57), keyed by
    the staff member and scoped to the object in the path. Use as
    ``Annotated[IdempotencyGuard, Depends(guard("name"))]``."""
    return idempotency(f"admin.{endpoint}", staff_principal_id, scope_to_path=True)


def public_id(raw: str, prefix: str) -> str:
    try:
        return normalize_public_id(raw, expected_prefix=prefix)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None


async def user_ref(session: AsyncSession, raw: str) -> tuple[uuid.UUID, str, str]:
    """``(id, public_id, username)`` of a consumer account, or ``404``."""
    row = (
        await session.execute(
            select(User.id, User.public_id, User.username).where(
                User.public_id == public_id(raw, "USR")
            )
        )
    ).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return row.id, row.public_id, row.username


async def optional_user_id(session: AsyncSession, raw: str | None) -> uuid.UUID | None:
    return None if raw is None else (await user_ref(session, raw))[0]


async def page[*Ts](
    session: AsyncSession,
    statement: Select[*Ts],
    *,
    created: InstrumentedAttribute[datetime],
    key: InstrumentedAttribute[Any],
    sort: str,
    cursor: str | None,
    limit: int,
) -> tuple[Sequence[Any], str | None]:
    """One page newest first, and the cursor of the next page (``None`` at the end)."""
    if cursor is not None:
        at, raw_after = cursor_datetime(cursor, sort)
        after: Any = raw_after
        if isinstance(key.type, PG_UUID):
            try:
                after = uuid.UUID(raw_after)
            except ValueError:
                raise invalid_cursor() from None
        elif isinstance(key.type, (Integer, BigInteger)):
            if not raw_after.isdigit():
                raise invalid_cursor()
            after = int(raw_after)
        statement = statement.where(or_(created < at, and_(created == at, key < after)))
    rows = (
        await session.execute(statement.order_by(created.desc(), key.desc()).limit(limit + 1))
    ).all()
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1]
        next_cursor = encode_cursor(sort, _value(last, created), _value(last, key))
        rows = rows[:limit]
    return rows, next_cursor


def _value(row: Any, column: InstrumentedAttribute[Any]) -> Any:
    mapping = row._mapping
    for candidate in (column, column.key):
        if candidate in mapping:
            return mapping[candidate]
    entity = row[0]
    return getattr(entity, column.key)
