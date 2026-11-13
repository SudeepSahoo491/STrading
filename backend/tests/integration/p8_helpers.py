"""Helpers for the P8 integration tests (owner decisions D-076; D-077)."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.staff import StaffPrincipal
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    owner_sql,
    run_jobs,
    submit_evidence,
)

PRICE = 2129 * RUPEE
# D-080 item 1: SUPER_ADMIN is the only active staff role. ADMIN exists for later
# delegation and is refused by every staff use case until the owner assigns it rights.
SUPER = StaffPrincipal("STF-SUPER", frozenset({"SUPER_ADMIN"}))
ADMIN = StaffPrincipal("STF-ADMIN", frozenset({"ADMIN"}))


@asynccontextmanager
async def admin_session(db_urls: DbUrls) -> AsyncIterator[AsyncSession]:
    """One transaction on the admin role (workers, finalization and staff use cases)."""
    async with database(db_urls.admin) as db, db.transaction() as session:
        yield session


async def points(db_urls: DbUrls, uid: object) -> int:
    rows = await execute(
        db_urls.migrator,
        "SELECT points_tenths FROM ledger.behaviour_accounts WHERE user_id = :u",
        {"u": uid},
    )
    return int(rows[0][0])


async def status(db_urls: DbUrls, uid: object) -> str:
    rows = await execute(
        db_urls.migrator, "SELECT status FROM core.users WHERE id = :u", {"u": uid}
    )
    return str(rows[0][0])


async def deduct(db_urls: DbUrls, uid: object, tenths: int) -> None:
    """A synthetic deduction (no order, no restriction) to set up a lower score."""
    await execute(
        db_urls.admin,
        "INSERT INTO ledger.behaviour_events (id, user_id, order_id, rule_code, step_no, "
        "points_before_tenths, points_change_tenths, points_after_tenths, actor_type, actor_id) "
        "SELECT gen_random_uuid(), a.user_id, NULL, 'TEST_DEDUCTION', 1, a.points_tenths, "
        "-CAST(:t AS integer), a.points_tenths - CAST(:t AS integer), 'SYSTEM', 'system:test' "
        "FROM ledger.behaviour_accounts a WHERE a.user_id = :u",
        {"u": uid, "t": tenths},
    )


async def behaviour_events(db_urls: DbUrls, uid: object) -> list[tuple[str, int, int, bool]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT rule_code, points_change_tenths, points_after_tenths, floor_applied "
        "FROM ledger.behaviour_events WHERE user_id = :u ORDER BY created_at, id",
        {"u": uid},
    )
    return [(r[0], r[1], r[2], r[3]) for r in rows]


async def restrictions(db_urls: DbUrls, uid: object) -> list[tuple[str, bool]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT source, lifted_at IS NOT NULL FROM core.account_restrictions "
        "WHERE user_id = :u ORDER BY created_at",
        {"u": uid},
    )
    return [(r[0], r[1]) for r in rows]


async def intervention_cases(db_urls: DbUrls, uid: object) -> list[tuple[str, str, str | None]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT public_id, status, decision FROM core.admin_intervention_cases "
        "WHERE user_id = :u ORDER BY created_at",
        {"u": uid},
    )
    return [(r[0], r[1], r[2]) for r in rows]


async def awaiting_seller(env: P6Env, seller: Account | None = None) -> tuple[Account, str, Any]:
    """An order whose buyer evidence was accepted: the seller's clock runs (D-056)."""
    seller = seller or await env.member(f"sel{secrets.token_hex(3)}")
    buyer = await env.member(f"buy{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
    row = await order_row(env, order_id)
    assert row["status"] == "AWAITING_SELLER_EVIDENCE"
    return seller, order_id, row["id"]


async def clock_back(env: P6Env, order_uuid: object, hours: int) -> None:
    await owner_sql(
        env.db_urls,
        "UPDATE core.orders SET seller_evidence_clock_started_at = "
        "now() - make_interval(hours => :h), "
        "buyer_evidence_accepted_at = now() - make_interval(hours => :h) WHERE id = :o",
        {"h": hours, "o": order_uuid},
    )


async def to_floor(env: P6Env, order_uuid: object) -> None:
    """12 h, 48 h and 72 h steps: 10.0 → 8.0 → 6.0 → 4.0 (the floor)."""
    for hours in (12, 48, 72):
        await clock_back(env, order_uuid, hours)
        await run_jobs(env.db_urls)


async def uid_of(env: P6Env, account: Account) -> uuid.UUID:
    return await user_id(env.db_urls, account.public_id)


async def under_review(env: P6Env, buyer: Account, seller: Account | None = None) -> str:
    """An order held after both evidences (D-068), then under review after the buyer asked."""
    seller = seller or await env.member(f"sel{secrets.token_hex(3)}")
    listing = await listing_for_sale(env, seller)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
    await submit_evidence(
        env, seller, order_id, "SELLER", amount_paise=PRICE, integrity=("INCONCLUSIVE", 20)
    )
    assert (await order_row(env, order_id))["status"] == "VERIFYING"
    helped = await env.api.post(f"/v1/orders/{order_id}/verification/request", buyer)
    assert helped.status_code == 200, helped.text
    await run_jobs(env.db_urls)
    assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"
    return order_id
