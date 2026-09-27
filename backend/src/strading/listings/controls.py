"""Listing controls (PDF §6 condition 7, §13, §28, §76; D-049 item 9, owner P5 rule K).

A publication needs every required control to pass. P5 evaluates the controls it can decide
from authoritative data and records them as ``PASSED`` (a failing one stops the request with
an error, so it is never recorded as passed). The controls whose engines belong to P8
(behaviour restrictions, fraud and risk rules, blocking fraud or copyright cases) are recorded
as ``PENDING_CONTROL``, which **never** counts as passed: a listing waits in
``PENDING_CONTROLS``, is not discoverable, and claims no final approval until P8 records an
authoritative result. P5 never fabricates a P8 result.

The database backs this: the ``PUBLISHED`` transition requires ``core.listing_controls_passed``,
and the consumer API role cannot record a P8 control as anything but ``PENDING_CONTROL``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.core.ids import uuid7
from strading.db.models.listings import ListingControlResult

ControlResult = Literal["PASSED", "FAILED", "PENDING_CONTROL"]

# Owned by P8 (must equal core.listing_required_controls() in migration 0007; a test checks).
P8_CONTROLS: Final = ("BEHAVIOUR_RESTRICTIONS", "FRAUD_RISK", "BLOCKING_CASES")
P8_PENDING_SOURCE: Final = "P8_PENDING"
P5_SOURCE: Final = "P5"

# Decided by P5 from authoritative data at publication (a failure raises, never records).
ORIGINAL_CONTROLS: Final = (
    "ACCOUNT_STATUS",
    "RIGHTS_GATE",
    "MODERATION_ELIGIBILITY",
    "OPEN_MODERATION_CASES",
    "PRICE_LIMITS",
    "CAPACITY",
)
RESALE_CONTROLS: Final = (
    "ACCOUNT_STATUS",
    "RIGHTS_GATE",
    "LICENCE_RESALE_PERMISSION",
    "PRODUCT_STATUS",
    "OPEN_MODERATION_CASES",
    "PRICE_LIMITS",
    "CAPACITY",
)

_LATEST = text(
    """
    SELECT DISTINCT ON (control_code) control_code, result
    FROM core.listing_control_results
    WHERE listing_id = :listing
    ORDER BY control_code, id DESC
    """
)


async def record(
    session: AsyncSession,
    *,
    listing_id: uuid.UUID,
    results: Iterable[tuple[str, ControlResult, str]],
    recorded_by: str,
) -> None:
    """Append ``(control_code, result, source)`` rows. Never updates an earlier result."""
    for control_code, result, source in results:
        await session.execute(
            pg_insert(ListingControlResult).values(
                id=uuid7(),
                listing_id=listing_id,
                control_code=control_code,
                result=result,
                source=source,
                recorded_by=recorded_by,
            )
        )


async def record_publication_checks(
    session: AsyncSession, *, listing_id: uuid.UUID, listing_type: str, recorded_by: str
) -> None:
    """At publication: the P5 controls (already enforced) as passed, the P8 ones as pending."""
    decided = ORIGINAL_CONTROLS if listing_type == "ORIGINAL" else RESALE_CONTROLS
    await record(
        session,
        listing_id=listing_id,
        results=[
            *((code, "PASSED", P5_SOURCE) for code in decided),
            *((code, "PENDING_CONTROL", P8_PENDING_SOURCE) for code in P8_CONTROLS),
        ],
        recorded_by=recorded_by,
    )


async def latest(session: AsyncSession, listing_id: uuid.UUID) -> dict[str, str]:
    rows = (await session.execute(_LATEST, {"listing": listing_id})).all()
    return {row.control_code: row.result for row in rows}


def all_passed(results: dict[str, str]) -> bool:
    """The same rule as ``core.listing_controls_passed``: every P8 control passed and no
    control's latest result is anything but ``PASSED``."""
    return all(results.get(code) == "PASSED" for code in P8_CONTROLS) and all(
        result == "PASSED" for result in results.values()
    )


def any_failed(results: dict[str, str]) -> bool:
    return any(result == "FAILED" for result in results.values())
