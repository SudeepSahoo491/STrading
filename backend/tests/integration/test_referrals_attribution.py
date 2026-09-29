"""Referral attribution at sign-up (PDF §19, §0A; owner decision D-069; D-024 approved).

No manual code field: attribution comes only from the referrer's App Link, is shown masked,
and is recorded only when the user confirms (a server-issued token bound to the sign-up
ticket) in the account-creation transaction. Once recorded it is immutable: one referrer, no
self-referral, serial numbers per referrer, append-only history.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid

import pytest

from strading.audit.writer import Actor
from strading.referrals import accountability
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import PERMISSION_DENIED, database, execute, expect_sqlstate
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import P6Env, p6_env, scalar
from tests.integration.referral_helpers import referral_api, referred_member

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
UNIQUE_VIOLATION = "23505"
RAISE_EXCEPTION = "P0001"


async def _referrals(env: P6Env, referrer: Account) -> list[tuple[str, int, str]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT u.username, r.sequence_no, r.attribution_source FROM core.referrals r "
        "JOIN core.users u ON u.id = r.referred_user_id "
        "JOIN core.users ref ON ref.id = r.referrer_user_id "
        "WHERE ref.public_id = :p ORDER BY r.sequence_no",
        {"p": referrer.public_id},
    )
    return [tuple(row) for row in rows]


async def test_a_confirmed_link_records_the_referral_with_serial_numbers(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("sudeep")
        api = referral_api(env)
        ticket = await api.ticket(env.next_phone())
        preview = await api.preview(ticket, await api.code(referrer))
        assert preview.status_code == 200, preview.text
        data = preview.json()["data"]
        assert data["referrer_display"] == "su***p"  # masked, never the full name or phone
        assert set(data) == {"referrer_display", "referral_confirmation", "expires_at"}
        assert (
            await api.register(ticket, "firstref", data["referral_confirmation"])
        ).status_code == 201
        await referred_member(env, referrer, "secondref")
        await referred_member(env, referrer, "thirdref")
        assert await _referrals(env, referrer) == [
            ("firstref", 1, "DEEP_LINK"),
            ("secondref", 2, "DEEP_LINK"),
            ("thirdref", 3, "DEEP_LINK"),
        ]
        audited = await scalar(
            env,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'referral.recorded'",
        )
        assert audited == 3


async def test_without_confirmation_nothing_is_recorded(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("noconfirm")
        api = referral_api(env)
        ticket = await api.ticket(env.next_phone())
        assert (await api.preview(ticket, await api.code(referrer))).status_code == 200
        # "Continue without referral": the token is simply not sent.
        assert (await api.register(ticket, "plainuser")).status_code == 201
        assert await _referrals(env, referrer) == []


async def test_a_forged_or_foreign_token_is_refused_and_the_ticket_stays_usable(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("tokenowner")
        api = referral_api(env)
        code = await api.code(referrer)
        mine = await api.ticket(env.next_phone())
        other = await api.ticket(env.next_phone())
        token_for_other = (await api.preview(other, code)).json()["data"]["referral_confirmation"]
        forged = "ro_" + secrets.token_urlsafe(32)
        for token in (forged, token_for_other):
            refused = await api.register(mine, "tokentaker", token)
            assert refused.status_code == 409, refused.text
            assert refused.json()["error"]["code"] == "REFERRAL_UNAVAILABLE"
        # Nothing was written; the same ticket still creates the account without a referral.
        assert (await api.register(mine, "tokentaker")).status_code == 201
        assert await _referrals(env, referrer) == []
        # A malformed token never reaches the database.
        third = await api.ticket(env.next_phone())
        assert (await api.register(third, "badformat", "not-a-token")).status_code == 422


async def test_a_token_works_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("onceonly")
        api = referral_api(env)
        ticket = await api.ticket(env.next_phone())
        token = (await api.preview(ticket, await api.code(referrer))).json()["data"][
            "referral_confirmation"
        ]
        assert (await api.register(ticket, "onceuser", token)).status_code == 201
        # The ticket is consumed with the token; replaying either fails.
        assert (await api.register(ticket, "onceagain", token)).status_code == 401
        assert len(await _referrals(env, referrer)) == 1


async def test_unknown_blocked_or_inactive_referrers_get_one_generic_answer(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("blockedref")
        api = referral_api(env)
        code = await api.code(referrer)
        ticket = await api.ticket(env.next_phone())
        for bad in ("REF-7F42K91QXM3A", "REF-A7H3", "not a code"):
            answer = await api.preview(ticket, bad)
            assert answer.status_code == 409
            assert answer.json()["error"]["code"] == "REFERRAL_UNAVAILABLE"
        # Blocked between preview and registration (an admin decision, P10 hook).
        token = (await api.preview(ticket, code)).json()["data"]["referral_confirmation"]
        referrer_id = await user_id(db_urls, referrer.public_id)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            assert await accountability.set_code_status(
                session,
                user_id=referrer_id,
                status="BLOCKED",
                actor=Actor("ADMIN", "staff:test"),
                reason="Referral accountability case",
            )
        late = await api.register(ticket, "lateuser", token)
        assert late.status_code == 409
        assert late.json()["error"]["code"] == "REFERRAL_UNAVAILABLE"
        assert (await api.register(ticket, "lateuser")).status_code == 201  # ticket still usable
        assert (await api.preview(await api.ticket(env.next_phone()), code)).status_code == 409
        blocked = await env.api.client.get(
            "/v1/referral/code", headers=bearer(referrer.access_token)
        )
        assert blocked.json()["data"]["status"] == "BLOCKED"
        assert blocked.json()["data"]["share_link"] is None
        assert await _referrals(env, referrer) == []


async def test_preview_needs_a_live_sign_up_ticket(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("ticketref")
        api = referral_api(env)
        code = await api.code(referrer)
        fake = await api.preview("st_" + secrets.token_urlsafe(32), code)
        assert fake.status_code == 401
        assert fake.json()["error"]["code"] == "SIGNUP_TICKET_INVALID"


async def test_concurrent_sign_ups_under_one_referrer_get_dense_serials(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("popular")
        api = referral_api(env)
        code = await api.code(referrer)
        tickets = [await api.ticket(env.next_phone()) for _ in range(6)]
        tokens = [
            (await api.preview(ticket, code)).json()["data"]["referral_confirmation"]
            for ticket in tickets
        ]
        results = await asyncio.gather(
            *(
                api.register(ticket, f"race{index}", token)
                for index, (ticket, token) in enumerate(zip(tickets, tokens, strict=True))
            )
        )
        assert [r.status_code for r in results] == [201] * 6
        serials = [row[1] for row in await _referrals(env, referrer)]
        assert serials == [1, 2, 3, 4, 5, 6]


async def test_the_database_keeps_attribution_immutable(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("immutable")
        referred = await referred_member(env, referrer, "stayput")
        other = await env.member("otherref")
        referrer_id = await user_id(db_urls, referrer.public_id)
        referred_id = await user_id(db_urls, referred.public_id)
        other_id = await user_id(db_urls, other.public_id)
        await referral_api(env).code(other)
        code_id = await scalar(
            env, "SELECT id FROM core.referral_codes WHERE user_id = :u", {"u": other_id}
        )

        def insert(referrer_uuid: uuid.UUID, referred_uuid: uuid.UUID, seq: int) -> str:
            return (
                "INSERT INTO core.referrals (id, referrer_user_id, referred_user_id, "
                "referral_code_id, sequence_no, attribution_source, confirmed_at) VALUES "
                f"(gen_random_uuid(), '{referrer_uuid}', '{referred_uuid}', '{code_id}', {seq}, "
                "'DEEP_LINK', now())"
            )

        # An existing account never gains a (second) referrer, on any role.
        await expect_sqlstate(db_urls.app, insert(other_id, referred_id, 1), CHECK_VIOLATION)
        # No self-referral.
        await expect_sqlstate(db_urls.migrator, insert(other_id, other_id, 1), CHECK_VIOLATION)
        # Rows are never edited or deleted, even by the owner.
        for statement in (
            f"UPDATE core.referrals SET referrer_user_id = '{other_id}' "
            f"WHERE referred_user_id = '{referred_id}'",
            f"DELETE FROM core.referrals WHERE referred_user_id = '{referred_id}'",
        ):
            await expect_sqlstate(db_urls.migrator, statement, RAISE_EXCEPTION)
        # The serial counter only advances by one, and a code never changes hands.
        await expect_sqlstate(
            db_urls.app,
            f"UPDATE core.referral_codes SET referrals_recorded = 5 WHERE id = '{code_id}'",
            CHECK_VIOLATION,
        )
        await expect_sqlstate(
            db_urls.app,
            f"UPDATE core.referral_codes SET user_id = '{referrer_id}' WHERE id = '{code_id}'",
            PERMISSION_DENIED,
        )
        # The consumer role cannot block or unblock a link, or write commissions.
        await expect_sqlstate(
            db_urls.app,
            f"UPDATE core.referral_codes SET status = 'BLOCKED' WHERE id = '{code_id}'",
            PERMISSION_DENIED,
        )
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            assert await accountability.referrer_of(session, referred_id) == referrer_id


async def test_the_accountability_sequence_is_available_to_p8(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        referrer = await env.member("sequencer")
        for name in ("seqone", "seqtwo", "seqthree"):
            await referred_member(env, referrer, name)
        referrer_id = await user_id(db_urls, referrer.public_id)
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            sequence = await accountability.direct_referrals(session, referrer_id)
        assert [item.sequence_no for item in sequence] == [1, 2, 3]
        assert {item.referred_status for item in sequence} == {"ACTIVE"}
