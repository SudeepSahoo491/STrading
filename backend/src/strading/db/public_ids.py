"""Insert a row with a fresh public ID, retrying once on a collision (D-046 B8, D-047 item 17).

Public IDs carry 60 random bits (D-041), so a collision is astronomically unlikely, but the
unique index would turn one into a failed request. ``insert_with_public_id`` runs the insert
in a SAVEPOINT; on a unique violation of *that table's* ``public_id`` constraint it rolls back
to the savepoint and tries once more with a new ID. Every other violation propagates
unchanged, so callers keep mapping their own constraints (for example usernames) as before.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable

from strading.core.ids import new_public_id

ATTEMPTS = 2


def violated_constraint(exc: IntegrityError) -> str | None:
    """The name of the constraint an ``IntegrityError`` reports, if the driver gives one."""
    for candidate in (exc.orig, getattr(exc.orig, "__cause__", None)):
        name = getattr(candidate, "constraint_name", None)
        if isinstance(name, str):
            return name
    return None


async def insert_with_public_id(
    session: AsyncSession,
    prefix: str,
    build: Callable[[str], Executable],
    *,
    constraint: str,
    new_id: Callable[[str], str] = new_public_id,
) -> str:
    """Execute ``build(public_id)``; returns the public ID that was stored."""
    for attempt in range(1, ATTEMPTS + 1):
        public_id = new_id(prefix)
        try:
            async with session.begin_nested():
                await session.execute(build(public_id))
        except IntegrityError as exc:
            if violated_constraint(exc) != constraint or attempt == ATTEMPTS:
                raise
            continue
        return public_id
    raise AssertionError("unreachable")  # pragma: no cover
