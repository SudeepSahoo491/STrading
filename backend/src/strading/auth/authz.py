"""Object-level authorization (IDOR protection, PDF §50).

Every query for a user-owned object is **scoped to the caller in SQL**: the owner condition
is part of the ``WHERE`` clause. Code never fetches a row by ID and checks its owner
afterwards, and never reveals whether someone else's object exists: a missing object and
another user's object both answer ``404 NOT_FOUND``.

Later phases use the same helper for orders, licences, owned items, tickets, evidence and
payout destinations.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, Row, Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from strading.auth.context import AuthContext
from strading.core.errors import AppError, ErrorCode


def owned_by(
    owner_column: InstrumentedAttribute[uuid.UUID], auth: AuthContext
) -> ColumnElement[bool]:
    """The ``WHERE`` condition that limits a query to the caller's own rows."""
    return owner_column == auth.user_id


async def fetch_owned_one[*Ts](
    session: AsyncSession,
    statement: Select[*Ts],
    *,
    owner_column: InstrumentedAttribute[uuid.UUID],
    auth: AuthContext,
) -> Row[*Ts]:
    """Run ``statement`` limited to the caller's rows; ``NOT_FOUND`` if nothing matches."""
    row = (await session.execute(statement.where(owned_by(owner_column, auth)))).one_or_none()
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return row
