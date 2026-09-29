"""Referral accountability (PDF §0A, §21A; owner decisions D-069 item 5, D-076 item 1; D-077):
any 10 distinct restricted direct referrals, or referrals #1-#4 all restricted, open one case,
freeze the referrer and block the link automatically (reversible); an admin decides; the
history survives restoration; nothing is permanent."""

from __future__ import annotations

import asyncio
import secrets
import uuid

import pytest

from strading.accounts import status as account_status
from strading.audit.writer import Actor
from strading.core.errors import AppError
from strading.core.ids import new_public_id, uuid7
from strading.referrals import accountability
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import RAISE_EXCEPTION, database, execute, expect_sqlstate
from tests.integration.order_helpers import owner_sql, p6_env, seed_user
from tests.integration.p8_helpers import ADMIN, SUPPORT, admin_session, restrictions, status

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

STAFF = Actor("ADMIN", "STF-ADMIN")


async def _referrer_with(db_urls: DbUrls, count: int) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """A referrer and ``count`` direct referrals with serials 1..count (fixture path)."""
    referrer = await seed_user(db_urls, f"rr{secrets.token_hex(4)}")
    code_id = uuid7()
    await owner_sql(
        db_urls,
        "INSERT INTO core.referral_codes (id, user_id, code, referrals_recorded) "
        "VALUES (:id, :u, :code, :n)",
        {"id": code_id, "u": referrer, "code": new_public_id("REF"), "n": count},
    )
    referred: list[uuid.UUID] = []
    for serial in range(1, count + 1):
        user = await seed_user(db_urls, f"rd{secrets.token_hex(4)}")
        await owner_sql(
            db_urls,
            "INSERT INTO core.referrals (id, referrer_user_id, referred_user_id, "
            "referral_code_id, sequence_no, attribution_source, confirmed_at) "
            "VALUES (:id, :r, :d, :c, :n, 'DEEP_LINK', now())",
            {"id": uuid7(), "r": referrer, "d": user, "c": code_id, "n": serial},
        )
        referred.append(user)
    return referrer, referred


async def _set(db_urls: DbUrls, user: uuid.UUID, to_status: str) -> None:
    async with admin_session(db_urls) as session:
        await account_status.change_status(
            session,
            user_id=user,
            to_status=to_status,
            reason_code="TEST_DECISION",
            reason="Set by the test (a staff decision stand-in)",
            actor=STAFF,
        )


async def _cases(db_urls: DbUrls, referrer: uuid.UUID) -> list[tuple[str, str, int]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT c.rule_code, c.status, (SELECT count(*) FROM "
        "core.referral_accountability_case_items i WHERE i.case_id = c.id) "
        "FROM core.referral_accountability_cases c WHERE c.referrer_user_id = :r "
        "ORDER BY c.created_at",
        {"r": referrer},
    )
    return [(r[0], r[1], int(r[2])) for r in rows]


async def _code_status(db_urls: DbUrls, referrer: uuid.UUID) -> str:
    rows = await execute(
        db_urls.migrator,
        "SELECT status FROM core.referral_codes WHERE user_id = :u",
        {"u": referrer},
    )
    return str(rows[0][0])


async def test_any_ten_distinct_restricted_referrals_in_any_order(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        referrer, referred = await _referrer_with(db_urls, 12)
        # Not the first ten, and never #1-#4 together (#1 and #4 stay active).
        order = [2, 5, 7, 8, 9, 10, 11, 12, 6, 3]
        statuses = ["FROZEN", "BLOCKED", "SUSPENDED"]
        for n, serial in enumerate(order[:9]):
            await _set(db_urls, referred[serial - 1], statuses[n % 3])
        assert await _cases(db_urls, referrer) == []
        assert await status(db_urls, referrer) == "ACTIVE"
        await _set(db_urls, referred[order[9] - 1], "FROZEN")
        assert await _cases(db_urls, referrer) == [("TEN_DISTINCT_RESTRICTED", "OPEN", 10)]
        # Owner answer (D-076): the referrer is frozen and the link blocked automatically.
        assert await status(db_urls, referrer) == "FROZEN"
        assert await restrictions(db_urls, referrer) == [("REFERRAL_ACCOUNTABILITY", False)]
        assert await _code_status(db_urls, referrer) == "BLOCKED"
        # Restoring a referred user keeps the history; a later referral joins the same case.
        await _set(db_urls, referred[1], "ACTIVE")
        await _set(db_urls, referred[0], "FROZEN")
        assert await _cases(db_urls, referrer) == [("TEN_DISTINCT_RESTRICTED", "OPEN", 11)]
        items = await execute(
            db_urls.migrator,
            "SELECT i.sequence_no, i.qualifying_count_at_time, e.to_status "
            "FROM core.referral_accountability_case_items i "
            "JOIN core.user_status_events e ON e.id = i.status_event_id ORDER BY i.sequence_no",
        )
        assert [i[0] for i in items] == [1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12]
        assert {i[2] for i in items} <= {"FROZEN", "BLOCKED", "SUSPENDED"}
        opened = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM audit.audit_logs "
            "WHERE action = 'referral.accountability_case_opened'",
        )
        assert opened == [(1,)]


async def test_the_first_four_referrals_rule(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        referrer, referred = await _referrer_with(db_urls, 6)
        for serial in (1, 2, 3, 5):
            await _set(db_urls, referred[serial - 1], "BLOCKED")
        assert await _cases(db_urls, referrer) == []  # any four is not the rule
        await _set(db_urls, referred[3], "FROZEN")  # #4 completes #1-#4
        assert await _cases(db_urls, referrer) == [("FIRST_FOUR_RESTRICTED", "OPEN", 4)]
        items = await execute(
            db_urls.migrator,
            "SELECT sequence_no FROM core.referral_accountability_case_items ORDER BY 1",
        )
        assert [i[0] for i in items] == [1, 2, 3, 4]
        assert await status(db_urls, referrer) == "FROZEN"
        assert await _code_status(db_urls, referrer) == "BLOCKED"


async def test_the_admin_decides_and_nothing_is_permanent(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        referrer, referred = await _referrer_with(db_urls, 4)
        for user in referred:
            await _set(db_urls, user, "SUSPENDED")
        [(rule, _, _)] = await _cases(db_urls, referrer)
        case = (
            await execute(
                db_urls.migrator,
                "SELECT public_id FROM core.referral_accountability_cases WHERE rule_code = :r",
                {"r": rule},
            )
        )[0][0]

        async def decide(principal: object) -> None:
            async with admin_session(db_urls) as session:
                await accountability.decide_case(
                    session,
                    principal,
                    case_public_id=case,
                    lift_restriction=True,
                    unblock_link=True,
                    reason="Referrals were victims of a shared-device fraud, not the referrer",
                )

        with pytest.raises(AppError) as caught:
            await decide(SUPPORT)
        assert caught.value.code.value == "FORBIDDEN"
        await decide(ADMIN)
        assert await status(db_urls, referrer) == "ACTIVE"
        assert await _code_status(db_urls, referrer) == "ACTIVE"
        assert await restrictions(db_urls, referrer) == [("REFERRAL_ACCOUNTABILITY", True)]
        assert await _cases(db_urls, referrer) == [("FIRST_FOUR_RESTRICTED", "DECIDED", 4)]
        with pytest.raises(AppError) as again:
            await decide(ADMIN)
        assert again.value.code.value == "CONFLICT_STATE"
        # The history is permanent even though the restriction was lifted.
        await expect_sqlstate(
            db_urls.migrator,
            "DELETE FROM core.referral_accountability_case_items",
            RAISE_EXCEPTION,
        )
        await expect_sqlstate(
            db_urls.migrator,
            "UPDATE core.referral_accountability_cases SET rule_code = 'FIRST_FOUR_RESTRICTED', "
            "qualifying_count = 0",
            "23514",
        )


async def test_only_direct_referrals_count(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        referrer, [child] = await _referrer_with(db_urls, 1)
        # The child's own referrals (level B for the referrer) count for the child only.
        grandchild_referrer, grandchildren = await _referrer_with(db_urls, 4)
        del grandchild_referrer
        for user in grandchildren:
            await _set(db_urls, user, "FROZEN")
        assert await _cases(db_urls, referrer) == []
        assert await status(db_urls, child) == "ACTIVE"


async def test_concurrent_status_changes_open_one_case(db_urls: DbUrls) -> None:
    async with p6_env(db_urls):
        referrer, referred = await _referrer_with(db_urls, 12)
        for user in referred[4:12]:  # 8 restricted, #1-#4 untouched
            await _set(db_urls, user, "FROZEN")

        async def freeze(user: uuid.UUID) -> None:
            async with database(db_urls.admin) as db, db.transaction() as session:
                await account_status.change_status(
                    session,
                    user_id=user,
                    to_status="BLOCKED",
                    reason_code="TEST_DECISION",
                    reason="concurrent",
                    actor=STAFF,
                )

        await asyncio.gather(freeze(referred[0]), freeze(referred[1]), freeze(referred[2]))
        cases = await _cases(db_urls, referrer)
        assert [c[0] for c in cases] == ["TEN_DISTINCT_RESTRICTED"]
        assert cases[0][2] >= 10
        assert await status(db_urls, referrer) == "FROZEN"
