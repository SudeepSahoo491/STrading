"""D-122 item 2 (owner), shortened to one hour by D-155: a listing stays for sale for its time
(``listing.lifetime``). An unsold listing then ends by
itself and the selling capacity it reserved returns to the seller; a listing locked for a buyer
is never ended under them."""

from __future__ import annotations

import pytest

from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.order_helpers import (
    create_order,
    listing_for_sale,
    owner_sql,
    p6_env,
    run_jobs,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _age(db_urls: DbUrls, listing: str, hours: int) -> None:
    await owner_sql(
        db_urls,
        "UPDATE core.listings SET published_at = now() - make_interval(hours => :h), "
        "for_sale_since = now() - make_interval(hours => :h) "
        "WHERE public_id = :l",
        {"h": hours, "l": listing},
    )


async def _status(db_urls: DbUrls, listing: str) -> str:
    rows = await execute(
        db_urls.migrator, "SELECT status FROM core.listings WHERE public_id = :l", {"l": listing}
    )
    return str(rows[0][0])


async def _released(db_urls: DbUrls, listing: str) -> list[tuple[str, str]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT c.kind, c.reason FROM ledger.resale_capacity_reservation_closures c "
        "JOIN ledger.resale_capacity_reservations r ON r.id = c.reservation_id "
        "JOIN core.listings l ON l.id = r.listing_id WHERE l.public_id = :l",
        {"l": listing},
    )
    return [(str(kind), str(reason)) for kind, reason in rows]


async def test_an_unsold_listing_ends_after_its_time_and_its_capacity_returns(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        old = await listing_for_sale(env, await env.member("oldseller"))
        new = await listing_for_sale(env, await env.member("newseller"))
        locked = await listing_for_sale(env, await env.member("lockseller"))
        await create_order(env, await env.member("lockbuyer"), locked)
        await _age(db_urls, old, 2)
        await _age(db_urls, new, 0)
        await _age(db_urls, locked, 2)
        counts = await run_jobs(db_urls)
        assert counts["listings_ended"] == 1
        assert await _status(db_urls, old) == "CANCELLED"
        assert await _released(db_urls, old) == [("RELEASED", "UNSOLD_TIMEOUT")]
        assert await _status(db_urls, new) == "PUBLISHED"
        assert await _status(db_urls, locked) == "LOCKED"
        events = await execute(
            db_urls.migrator,
            "SELECT e.reason FROM core.listing_status_events e JOIN core.listings l "
            "ON l.id = e.listing_id WHERE l.public_id = :l AND e.to_status = 'CANCELLED'",
            {"l": old},
        )
        assert events == [("UNSOLD_TIMEOUT",)]
        # Once is enough: a second pass changes nothing.
        assert (await run_jobs(db_urls))["listings_ended"] == 0
