"""Behaviour points, the 4.0 floor, automatic restriction, admin restoration and recovery
(PDF §0A, §17, §18, §21A; owner decisions D-056, D-062, D-076; D-077)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from strading.auth.context import AuthContext
from strading.behaviour import staff as behaviour_staff
from strading.core.errors import AppError
from strading.payments import jobs
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    execute,
    expect_sqlstate,
)
from tests.integration.order_helpers import P6Env, p6_env, run_jobs, scalar, seed_user
from tests.integration.p8_helpers import (
    ADMIN,
    PRICE,
    SUPPORT,
    admin_session,
    awaiting_seller,
    behaviour_events,
    clock_back,
    deduct,
    intervention_cases,
    points,
    restrictions,
    status,
    to_floor,
    uid_of,
)
from tests.integration.product_helpers import publish
from tests.integration.referral_helpers import completed_purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
RECOVERY = {
    "recovery_step_tenths": 1,
    "daily_recovery_cap_tenths": 10,
    "max_points_tenths": 100,
    "first_restore_tenths": 5,
}


async def _help(env: P6Env, account: Account) -> Any:
    response = await env.api.client.post(
        "/v1/behaviour/help-request", headers=bearer(account.access_token)
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def _restore(db_urls: DbUrls, principal: object, user: str, case: str, amount: int) -> int:
    async with admin_session(db_urls) as session:
        return await behaviour_staff.restore_points(
            session,
            principal,
            user_public_id=user,
            case_public_id=case,
            amount_tenths=amount,
            reason="Reviewed after the user asked for help",
        )


async def _restore_error(
    db_urls: DbUrls, principal: object, user: str, case: str, amount: int
) -> str:
    with pytest.raises(AppError) as caught:
        await _restore(db_urls, principal, user, case, amount)
    return caught.value.code.value


async def test_a_new_account_starts_at_ten(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("newbehaviour")
        assert await points(db_urls, await uid_of(env, member)) == 100
        headers = bearer(member.access_token)
        summary = (await env.api.client.get("/v1/behaviour/summary", headers=headers)).json()
        assert summary["data"]["points_display"] == "10.0 / 10"
        assert summary["data"]["restricted"] is False
        assert summary["data"]["open_cases"] == []
        me = (await env.api.client.get("/v1/me", headers=headers)).json()["data"]
        assert me["behaviour_points_display"] == "10.0 / 10"
        history = (await env.api.client.get("/v1/behaviour/history", headers=headers)).json()
        assert history["data"] == {"items": [], "next_cursor": None}


async def test_the_timer_schedule_reaches_the_floor_and_restricts(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, order = await awaiting_seller(env)
        uid = await uid_of(env, seller)
        await clock_back(env, order, 12)
        await run_jobs(db_urls)
        assert await points(db_urls, uid) == 80
        await clock_back(env, order, 48)
        await run_jobs(db_urls)
        assert await points(db_urls, uid) == 60
        assert await status(db_urls, uid) == "ACTIVE"
        await clock_back(env, order, 72)
        await run_jobs(db_urls)
        # The floor (owner D-076): exactly 4.0, restricted automatically, one case.
        assert await points(db_urls, uid) == 40
        assert await status(db_urls, uid) == "FROZEN"
        assert await restrictions(db_urls, uid) == [("BEHAVIOUR_FLOOR", False)]
        [(case, case_status, _)] = await intervention_cases(db_urls, uid)
        assert case_status == "OPEN"
        # Later steps are recorded at the floor, taking nothing, and never open a second case.
        await clock_back(env, order, 120)
        await run_jobs(db_urls)
        events = await behaviour_events(db_urls, uid)
        assert [e[1:] for e in events] == [
            (-20, 80, False),
            (-20, 60, False),
            (-20, 40, False),
            (0, 40, True),
            (0, 40, True),
        ]
        assert [c[0] for c in await intervention_cases(db_urls, uid)] == [case]
        # Duplicate and concurrent timer deliveries never deduct twice (§17).
        async with database(db_urls.admin, pool_size=4) as db:
            await asyncio.gather(*(jobs.seller_timer_steps(db) for _ in range(4)))
        await run_jobs(db_urls)
        assert len(await behaviour_events(db_urls, uid)) == 5
        status_events = await execute(
            db_urls.migrator,
            "SELECT from_status, to_status, reason_code FROM core.user_status_events "
            "WHERE user_id = :u",
            {"u": uid},
        )
        assert status_events == [("ACTIVE", "FROZEN", "RESTRICTED_BEHAVIOUR_FLOOR")]


async def test_a_restricted_account_keeps_read_and_help_access(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        seller, _, order = await awaiting_seller(env)
        uid = await uid_of(env, seller)
        await to_floor(env, order)
        headers = bearer(seller.access_token)
        client = env.api.client
        # Sign-in, history, rewards, confirmed commission and help stay available (D-076).
        me = (await client.get("/v1/me", headers=headers)).json()["data"]
        assert me["status"] == "FROZEN"
        assert me["behaviour_points_display"] == "4.0 / 10"
        assert me["capabilities"] == {"can_buy": False, "can_sell": False, "can_create": False}
        for path in (
            "/v1/rewards/summary",
            "/v1/rewards/history",
            "/v1/referral/commission-history",
            "/v1/orders",
            "/v1/behaviour/history",
        ):
            assert (await client.get(path, headers=headers)).status_code == 200, path
        summary = (await client.get("/v1/behaviour/summary", headers=headers)).json()["data"]
        assert summary["restricted"] is True
        assert summary["restrictions"] == ["BEHAVIOUR_FLOOR"]
        assert [c["help_requested"] for c in summary["open_cases"]] == [False]
        asked = await _help(env, seller)
        assert [c["help_requested"] for c in asked["requested"]] == [True]
        await _help(env, seller)  # asking again changes nothing
        assert await scalar(env, "SELECT count(*) FROM core.case_help_requests") == 1
        # Balance, capacity and every other financial change are frozen.
        listing = await client.post(
            "/v1/listings",
            json={"listing_type": "ORIGINAL", "product_id": "PRD-0000000000AA", "price_paise": 1},
            headers={**headers, "Idempotency-Key": "k-restricted-listing"},
        )
        assert listing.json()["error"]["code"] == "ACCOUNT_RESTRICTED"
        destination = await client.post(
            "/v1/payment-destinations",
            json={"type": "UPI", "upi_vpa": "frozen@okaxis"},
            headers={**headers, "Idempotency-Key": "k-restricted-destination"},
        )
        assert destination.status_code in {403, 401}
        # The first-1000 bonus is locked while restricted (the P7 hook, D-073).
        states = await execute(
            db_urls.migrator,
            "SELECT s.state FROM ledger.promotion_grant_states s "
            "JOIN ledger.promotion_grants g ON g.id = s.grant_id WHERE g.user_id = :u",
            {"u": uid},
        )
        assert states == [("LOCKED",)]


async def test_admin_restoration_and_a_second_restriction(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        seller, _, order_a = await awaiting_seller(env)
        _, _, order_b = await awaiting_seller(env, seller)
        uid = await uid_of(env, seller)
        await to_floor(env, order_a)
        [(case1, _, _)] = await intervention_cases(db_urls, uid)
        user = seller.public_id

        # Only after the user asks for help, only staff with the role, only their own case.
        assert await _restore_error(db_urls, ADMIN, user, case1, 5) == "CONFLICT_STATE"
        await _help(env, seller)
        assert await _restore_error(db_urls, SUPPORT, user, case1, 5) == "FORBIDDEN"
        consumer = AuthContext(uid, user, uid, "SES-0000000000AA", "FROZEN", None)
        assert await _restore_error(db_urls, consumer, user, case1, 5) == "FORBIDDEN"
        other = await env.member("othermember")
        assert await _restore_error(db_urls, ADMIN, other.public_id, case1, 5) == "NOT_FOUND"
        # The first restoration is exactly +0.5 (owner D-076).
        assert await _restore_error(db_urls, ADMIN, user, case1, 10) == "VALIDATION_ERROR"
        assert await _restore(db_urls, ADMIN, user, case1, 5) == 45
        assert await status(db_urls, uid) == "ACTIVE"
        assert await restrictions(db_urls, uid) == [("BEHAVIOUR_FLOOR", True)]
        assert (await intervention_cases(db_urls, uid))[0][1:] == ("DECIDED", "RESTORE_POINTS")
        assert await _restore_error(db_urls, ADMIN, user, case1, 5) == "CONFLICT_STATE"

        # Another -2.0: the floor holds at 4.0 (never 2.5), restricted again, a new case.
        await clock_back(env, order_b, 12)
        await run_jobs(db_urls)
        assert await points(db_urls, uid) == 40
        assert (await behaviour_events(db_urls, uid))[-1][1:] == (-5, 40, True)
        assert await status(db_urls, uid) == "FROZEN"
        cases = await intervention_cases(db_urls, uid)
        assert [c[1] for c in cases] == ["DECIDED", "OPEN"]
        case2 = cases[1][0]
        # The admin may keep the account restricted ...
        async with admin_session(db_urls) as session:
            await behaviour_staff.keep_restricted(
                session, ADMIN, user_public_id=user, case_public_id=case2, reason="Keep for now"
            )
        assert await status(db_urls, uid) == "FROZEN"
        # ... and a later floor event opens a new case, where the admin chooses the amount.
        await clock_back(env, order_a, 96)
        await run_jobs(db_urls)
        cases = await intervention_cases(db_urls, uid)
        assert [c[1:] for c in cases] == [
            ("DECIDED", "RESTORE_POINTS"),
            ("DECIDED", "KEEP_RESTRICTED"),
            ("OPEN", None),
        ]
        await _help(env, seller)
        case3 = cases[2][0]
        assert await _restore_error(db_urls, ADMIN, user, case3, 61) == "VALIDATION_ERROR"
        assert await _restore(db_urls, ADMIN, user, case3, 30) == 70
        assert await status(db_urls, uid) == "ACTIVE"
        # The bonus followed every status change: locked, unlocked, locked, unlocked.
        events = await execute(
            db_urls.migrator,
            "SELECT e.event_type FROM ledger.promotion_grant_events e "
            "JOIN ledger.promotion_grants g ON g.id = e.grant_id WHERE g.user_id = :u "
            "ORDER BY e.seq_no",
            {"u": uid},
        )
        assert [e[0] for e in events] == ["GRANTED", "LOCKED", "UNLOCKED", "LOCKED", "UNLOCKED"]
        audited = await execute(
            db_urls.migrator,
            "SELECT action FROM audit.audit_logs WHERE action LIKE 'behaviour.%' "
            "ORDER BY chain_position",
        )
        assert [a[0] for a in audited].count("behaviour.restored") == 2
        assert "behaviour.kept_restricted" in [a[0] for a in audited]


async def test_recovery_points_the_daily_cap_and_the_maximum(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("recbuyer")
        sellers = [await env.member(f"recseller{n}") for n in range(3)]
        buyer_id = await uid_of(env, buyer)
        seller_ids = [await uid_of(env, s) for s in sellers]
        await deduct(db_urls, buyer_id, 10)  # 9.0
        await deduct(db_urls, seller_ids[0], 1)  # 9.9
        await publish(db_urls, "behaviour.recovery", {**RECOVERY, "daily_recovery_cap_tenths": 2})

        # Different sellers each time (a repeated pair is itself a fraud signal, P6).
        await completed_purchase(env, sellers[0], buyer, price=PRICE)
        assert await points(db_urls, buyer_id) == 91  # +0.1 for the completed purchase
        assert await points(db_urls, seller_ids[0]) == 100  # +0.1 for the verified sale
        assert (await behaviour_events(db_urls, buyer_id))[-1][:2] == ("RECOVERY_PURCHASE", 1)
        assert (await behaviour_events(db_urls, seller_ids[0]))[-1][:2] == ("RECOVERY_SALE", 1)

        await completed_purchase(env, sellers[1], buyer, price=PRICE)
        assert await points(db_urls, buyer_id) == 92
        assert await behaviour_events(db_urls, seller_ids[1]) == []  # already 10.0: never above
        await completed_purchase(env, sellers[2], buyer, price=PRICE)
        assert await points(db_urls, buyer_id) == 92  # the daily cap (+0.2 in this policy)
        rules = [e[0] for e in await behaviour_events(db_urls, buyer_id)]
        assert rules.count("RECOVERY_PURCHASE") == 2


async def test_an_unverified_utr_earns_nothing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, _, _ = await awaiting_seller(env)
        buyer_ids = await execute(
            db_urls.migrator,
            "SELECT buyer_user_id FROM core.orders WHERE seller_user_id = :s",
            {"s": await uid_of(env, seller)},
        )
        buyer_id = buyer_ids[0][0]
        await deduct(db_urls, buyer_id, 10)
        await run_jobs(db_urls)
        assert await points(db_urls, buyer_id) == 90  # the buyer's evidence alone earns nothing


async def test_the_database_guards_behaviour(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        member = await env.member("guardbehaviour")
        uid = await uid_of(env, member)

        def event(before: int, change: int, rule: str = "TEST_DEDUCTION", extra: str = "") -> str:
            return (
                "INSERT INTO ledger.behaviour_events (id, user_id, order_id, rule_code, step_no, "
                "points_before_tenths, points_change_tenths, points_after_tenths, actor_type, "
                f"actor_id{extra and ', case_ref'}) VALUES (gen_random_uuid(), '{uid}', NULL, "
                f"'{rule}', 1, {before}, {change}, {before + change}, 'SYSTEM', 'test'"
                f"{extra and ', ' + extra})"
            )

        await expect_sqlstate(db_urls.app, event(100, -20), PERMISSION_DENIED)
        await expect_sqlstate(db_urls.admin, event(90, -20), CHECK_VIOLATION)  # not the score
        await expect_sqlstate(db_urls.admin, event(100, -70), CHECK_VIOLATION)  # below 4.0
        await expect_sqlstate(db_urls.admin, event(100, 5), CHECK_VIOLATION)  # a step adds
        await expect_sqlstate(
            db_urls.admin, event(100, 1, "RECOVERY_PURCHASE"), CHECK_VIOLATION
        )  # no completed order
        await expect_sqlstate(
            db_urls.admin, event(100, 0, "ADMIN_RESTORE"), CHECK_VIOLATION
        )  # no case, no admin
        bare = await seed_user(db_urls, "bareaccount")  # no behaviour account yet
        await expect_sqlstate(
            db_urls.app,
            f"INSERT INTO ledger.behaviour_accounts (user_id, points_tenths) VALUES ('{bare}', 50)",
            CHECK_VIOLATION,
        )  # every account starts at 10.0
        await expect_sqlstate(
            db_urls.migrator,
            f"UPDATE ledger.behaviour_accounts SET points_tenths = 30 WHERE user_id = '{uid}'",
            CHECK_VIOLATION,
        )
        await expect_sqlstate(
            db_urls.migrator,
            f"DELETE FROM ledger.behaviour_accounts WHERE user_id = '{uid}'",
            RAISE_EXCEPTION,
        )
        # Statuses change only with their event, through the trusted function.
        await expect_sqlstate(
            db_urls.admin,
            f"UPDATE core.users SET status = 'FROZEN' WHERE id = '{uid}'",
            PERMISSION_DENIED,
        )
        await expect_sqlstate(
            db_urls.migrator,
            f"UPDATE core.users SET status = 'FROZEN' WHERE id = '{uid}'",
            CHECK_VIOLATION,
        )
        await execute(
            db_urls.admin,
            f"SELECT core.change_user_status('{uid}', 'SUSPENDED', 'TEST', 'test', 'ADMIN', "
            "'STF-ADMIN', NULL)",
        )
        assert await status(db_urls, uid) == "SUSPENDED"
        await expect_sqlstate(
            db_urls.migrator, "UPDATE core.user_status_events SET reason = 'x'", RAISE_EXCEPTION
        )
        await expect_sqlstate(
            db_urls.app,
            f"SELECT core.change_user_status('{uid}', 'ACTIVE', 'TEST', 'test', 'SYSTEM', "
            "'x', NULL)",
            PERMISSION_DENIED,
        )
