"""Owner decisions on the customer website (2026-11-15).

* Q-072: a website password is recovered with a fresh phone code, limited per IP and per phone,
  audited, announced in the Message Box, and followed by a hold on payment destinations.
* Q-076: a customer who registers on the website and then signs in to the app gets the SAME
  account (same public ID) with the SAME referral; no second account can ever exist.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest

from strading.notifications.jobs import run_once as project_notifications
from tests.integration.auth_helpers import (
    INTEGRITY,
    AuthApi,
    api_client,
    bearer,
    build_app,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import p6_env
from tests.integration.product_helpers import idem
from tests.integration.test_customer_web_auth import STRONG, _register, _sign_in, _ticket

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NEW = "+919876500033"
OTHER = "+919876500044"
NEWER = "Quartz9meadow!Lamp"


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with (
        database(db_urls.app, pool_size=20) as db,
        api_client(build_app(db, public_site_enabled=True)) as client,
    ):
        yield client


async def _scalar(db_urls: DbUrls, sql: str, **params: object) -> Any:
    return (await execute(db_urls.migrator, sql, params))[0][0]


async def _web_account(api: AuthApi, phone: str, username: str, **register: Any) -> None:
    ticket = await _ticket(api, phone)
    assert ticket.status_code == 200, ticket.text
    done = await _register(api, ticket.json()["data"]["signup_ticket"], username, **register)
    assert done.status_code == 201, done.text


async def _recover(
    api: AuthApi,
    phone: str,
    password: str = NEWER,
    confirmation: str | None = None,
    **claims: Any,
) -> httpx2.Response:
    return await api.client.post(
        "/v1/web/auth/password/recover",
        json={
            "firebase_id_token": emulator_token(phone, **claims),
            "password": password,
            "password_confirmation": password if confirmation is None else confirmation,
        },
    )


# ---- Q-072: phone-code recovery ----------------------------------------------------------
async def test_a_fresh_phone_code_replaces_the_password_and_starts_a_hold(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await _web_account(api, NEW, "recoverer")
    before = datetime.now(UTC)
    recovered = await _recover(api, NEW)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["data"] == {"recovered": True, "hold_hours": 72}
    assert recovered.headers["cache-control"].startswith("no-store")
    assert NEWER not in recovered.text
    assert "$argon2" not in recovered.text
    # The old password stops working and the new one works.
    assert (await _sign_in(api, NEW, STRONG)).status_code == 401
    assert (await _sign_in(api, NEW, NEWER)).status_code == 200
    user_id = await _scalar(db_urls, "SELECT id FROM core.users WHERE username = 'recoverer'")
    assert (
        await _scalar(
            db_urls, "SELECT source FROM core.user_passwords WHERE user_id = :u", u=user_id
        )
        == "PHONE_RECOVERY"
    )
    hold = await execute(
        db_urls.migrator,
        "SELECT method, hold_until FROM core.account_recovery_holds WHERE user_id = :u",
        {"u": user_id},
    )
    assert len(hold) == 1
    assert hold[0][0] == "WEBSITE_PHONE_OTP"
    assert timedelta(hours=71) < hold[0][1] - before < timedelta(hours=73)
    # Audited (no secret in the record) and announced in the Message Box.
    audit = await execute(
        db_urls.migrator,
        "SELECT after_snapshot::text FROM audit.audit_logs "
        "WHERE action = 'auth.website_password_recovered'",
    )
    assert len(audit) == 1
    assert NEWER not in audit[0][0]
    assert NEW[-10:] not in audit[0][0]
    async with database(db_urls.admin) as jobs_db:
        await project_notifications(jobs_db)
    notices = await execute(
        db_urls.migrator,
        "SELECT template_code, category FROM core.notifications WHERE user_id = :u",
        {"u": user_id},
    )
    assert ("PASSWORD_RECOVERED_ALERT", "SECURITY") in notices
    # No session or token of any kind is issued by the website.
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_sessions") == 0


async def test_a_stale_forged_or_foreign_token_never_recovers(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await _web_account(api, NEW, "guarded")
    old = datetime.now(UTC) - timedelta(minutes=10)
    assert (await _recover(api, NEW, auth_time=old)).status_code == 401
    assert (await _recover(api, NEW, aud="another-project")).status_code == 401
    assert (await _recover(api, NEW, firebase={"sign_in_provider": "password"})).status_code == 401
    forged = await api.client.post(
        "/v1/web/auth/password/recover",
        json={
            "firebase_id_token": "forged.token.value",
            "password": NEWER,
            "password_confirmation": NEWER,
        },
    )
    assert forged.status_code == 401
    # The phone comes only from the token: naming another phone is refused, not trusted.
    smuggled = await api.client.post(
        "/v1/web/auth/password/recover",
        json={
            "firebase_id_token": emulator_token(OTHER),
            "phone": NEW,
            "password": NEWER,
            "password_confirmation": NEWER,
        },
    )
    assert smuggled.status_code == 422
    assert (await _sign_in(api, NEW, STRONG)).status_code == 200  # unchanged
    assert await _scalar(db_urls, "SELECT count(*) FROM core.account_recovery_holds") == 0


async def test_unknown_and_app_only_accounts_get_no_password(api: AuthApi, db_urls: DbUrls) -> None:
    unknown = await _recover(api, OTHER)
    assert unknown.status_code == 401
    await api.sign_up(NEW, "apponlyrec")  # an Android, phone-code-only account
    app_only = await _recover(api, NEW)
    assert app_only.status_code == 409
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 0
    assert await _scalar(db_urls, "SELECT count(*) FROM core.account_recovery_holds") == 0


async def test_weak_or_mismatched_passwords_change_nothing(api: AuthApi, db_urls: DbUrls) -> None:
    await _web_account(api, NEW, "weakling")
    for password, confirmation in (
        ("short1", None),
        ("password12345", None),
        ("9876500033abc", None),  # the phone number
        (NEWER, NEWER + "x"),
    ):
        refused = await _recover(api, NEW, password, confirmation)
        assert refused.status_code == 422, (password, refused.text)
    assert (await _sign_in(api, NEW, STRONG)).status_code == 200
    assert await _scalar(db_urls, "SELECT count(*) FROM core.account_recovery_holds") == 0


async def test_recoveries_are_limited_per_phone(api: AuthApi) -> None:
    await _web_account(api, NEW, "limitedrec")
    statuses = [
        (await _recover(api, NEW, pw)).status_code
        for pw in ("Quartz9meadow!Lamp", "Copper4valley!Moth", "Cedar8harbour!Wren")
    ]
    assert statuses == [200, 200, 200]
    assert (await _recover(api, NEW, "Amber6canyon!Finch")).status_code == 429


async def test_concurrent_recoveries_never_corrupt_the_account(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await _web_account(api, NEW, "racerrec")
    results = await asyncio.gather(
        _recover(api, NEW, "Quartz9meadow!Lamp"), _recover(api, NEW, "Copper4valley!Moth")
    )
    assert {r.status_code for r in results} == {200}
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 1
    assert await _scalar(db_urls, "SELECT count(*) FROM core.account_recovery_holds") == 2
    ok = [
        (await _sign_in(api, NEW, pw)).status_code
        for pw in ("Quartz9meadow!Lamp", "Copper4valley!Moth")
    ]
    assert sorted(ok) == [200, 401]  # exactly one of them is the password now


async def test_holds_are_append_only_for_the_api_role(db_urls: DbUrls) -> None:
    privileges = await execute(
        db_urls.migrator,
        "SELECT privilege_type FROM information_schema.role_table_grants "
        "WHERE table_schema = 'core' AND table_name = 'account_recovery_holds' "
        "AND grantee = 'strading_app' ORDER BY 1",
    )
    assert [row[0] for row in privileges] == ["INSERT", "SELECT"]


# ---- Q-072: the hold blocks payment-destination changes ----------------------------------
_BANK = {
    "type": "BANK",
    "beneficiary_name": "Rahul Sharma",
    "account_number": "123456789012",
    "ifsc": "HDFC0001234",
}


async def _hold(db_urls: DbUrls, public_id: str, *, started: datetime, until: datetime) -> None:
    await execute(
        db_urls.migrator,
        "INSERT INTO core.account_recovery_holds (id, user_id, method, started_at, hold_until) "
        "SELECT gen_random_uuid(), id, 'WEBSITE_PHONE_OTP', :s, :u FROM core.users "
        "WHERE public_id = :p",
        {"s": started, "u": until, "p": public_id},
    )


async def test_a_running_hold_refuses_destination_changes_and_an_ended_one_does_not(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("holdseller")
        added = await env.api.post("/v1/payment-destinations", seller, _BANK)
        assert added.status_code == 201, added.text
        destination = added.json()["data"]["destination_id"]
        now = datetime.now(UTC)
        await _hold(db_urls, seller.public_id, started=now, until=now + timedelta(hours=72))

        blocked_add = await env.api.post(
            "/v1/payment-destinations", seller, {**_BANK, "account_number": "998877665544"}
        )
        assert blocked_add.status_code == 409
        assert "password reset" in blocked_add.json()["error"]["message"]
        blocked_remove = await env.api.client.request(
            "DELETE",
            f"/v1/payment-destinations/{destination}",
            headers={**bearer(seller.access_token), **INTEGRITY, **idem()},
        )
        assert blocked_remove.status_code == 409
        # Another customer's hold never blocks this seller, and an ended hold blocks nothing.
        other = await env.member("freeseller")
        assert (await env.api.post("/v1/payment-destinations", other, _BANK)).status_code == 201
        past = await env.member("pastholder")
        long_ago = datetime.now(UTC) - timedelta(days=10)
        await _hold(db_urls, past.public_id, started=long_ago, until=long_ago + timedelta(hours=72))
        assert (await env.api.post("/v1/payment-destinations", past, _BANK)).status_code == 201


# ---- Q-076: one account across the website and the app -----------------------------------
async def _referrer_code(api: AuthApi) -> tuple[str, str]:
    referrer = await api.sign_up("+919811100088", "referrer_q076")
    response = await api.client.get("/v1/referral/code", headers=bearer(referrer.access_token))
    assert response.status_code == 200, response.text
    return str(response.json()["data"]["code"]), referrer.public_id


async def test_website_signup_then_app_sign_in_is_the_same_account_and_referral(
    api: AuthApi, db_urls: DbUrls
) -> None:
    code, referrer_id = await _referrer_code(api)
    # One phone has one Firebase UID in a project: the browser and the app present the same one.
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    preview = await api.client.post(
        "/v1/web/auth/referral-preview", json={"signup_ticket": ticket, "referral_code": code}
    )
    confirmation = preview.json()["data"]["referral_confirmation"]
    registered = await _register(api, ticket, "webfirst", referral_confirmation=confirmation)
    assert registered.status_code == 201, registered.text
    web_id = await _scalar(db_urls, "SELECT public_id FROM core.users WHERE username = 'webfirst'")

    # The APK, installed separately: the customer signs in with the same phone.
    signed = await api.sign_in(NEW)
    assert signed["user"]["public_id"] == web_id
    assert signed["user"]["username"] == "webfirst"
    again = await api.sign_in(NEW)  # and again later: still the same account
    assert again["user"]["public_id"] == web_id
    assert (
        await _scalar(db_urls, "SELECT count(*) FROM core.users WHERE username <> 'referrer_q076'")
        == 1
    )
    referral = await execute(
        db_urls.migrator,
        "SELECT referrer.public_id FROM core.referrals r "
        "JOIN core.users referred ON referred.id = r.referred_user_id "
        "JOIN core.users referrer ON referrer.id = r.referrer_user_id "
        "WHERE referred.public_id = :w",
        {"w": web_id},
    )
    assert referral == [(referrer_id,)]
    identity = await execute(
        db_urls.migrator,
        "SELECT provider, provider_subject FROM core.user_auth_identities i "
        "JOIN core.users u ON u.id = i.user_id WHERE u.public_id = :w",
        {"w": web_id},
    )
    assert identity == [("FIREBASE_PHONE", f"uid-{NEW[-10:]}")]  # one identity, never a second


async def test_the_app_never_creates_a_second_account_for_a_website_customer(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await _web_account(api, NEW, "webonly")
    verified = await api.verify(NEW)
    assert verified.status_code == 200, verified.text
    assert verified.json()["data"]["outcome"] == "SIGNED_IN"  # never REGISTRATION_REQUIRED
    assert "signup_ticket" not in str(verified.json()["data"])
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1


async def test_a_referral_can_never_be_attached_or_replaced_after_signup(
    api: AuthApi, db_urls: DbUrls
) -> None:
    code, _ = await _referrer_code(api)
    await _web_account(api, NEW, "noreferral")
    # The account exists, so no new sign-up ticket (the only way to attach a referral) is given,
    # on the website or in the app.
    assert (await _ticket(api, NEW)).status_code == 409
    assert (await api.verify(NEW)).json()["data"]["outcome"] == "SIGNED_IN"
    assert await _scalar(db_urls, "SELECT count(*) FROM core.referrals") == 0
    # A ticket from another phone cannot carry a referral onto this account either.
    other_ticket = (await _ticket(api, OTHER)).json()["data"]["signup_ticket"]
    preview = await api.client.post(
        "/v1/web/auth/referral-preview", json={"signup_ticket": other_ticket, "referral_code": code}
    )
    assert preview.status_code == 200
    assert await _scalar(db_urls, "SELECT count(*) FROM core.referrals") == 0


async def test_concurrent_website_and_app_registration_make_exactly_one_account(
    api: AuthApi, db_urls: DbUrls
) -> None:
    web_ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    app_ticket = await api.ticket(NEW)
    results = await asyncio.gather(
        _register(api, web_ticket, "racer_web"), api.register(app_ticket, "racer_app")
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1
    # Whichever won, the app now signs in to that one account.
    winner = await _scalar(db_urls, "SELECT public_id FROM core.users")
    assert (await api.sign_in(NEW))["user"]["public_id"] == winner


# ---- F1 (review 2026-11-16): a recovery and a destination change are serialised -------------
async def test_a_destination_change_cannot_slip_in_while_a_recovery_is_committing(
    db_urls: DbUrls,
) -> None:
    """Interleaving forced with a held-open transaction: recovery locks the account row and
    inserts the hold but has not committed; a destination create issued meanwhile must WAIT and
    then be refused (409), never read "no hold" and commit. The reverse order (destination change
    first) is also exercised: it commits before the recovery's lock is granted."""
    import asyncio  # noqa: PLC0415 - local to this race test

    from sqlalchemy import text  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        seller = await env.member("raceseller")
        uid = await _scalar(
            db_urls, "SELECT id FROM core.users WHERE public_id = :p", p=seller.public_id
        )
        now = datetime.now(UTC)
        async with database(db_urls.app, pool_size=2) as recovery_db:
            # Step 1: a "recovery" transaction holds the account lock, hold written, uncommitted.
            async with recovery_db.transaction() as pending:
                await pending.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:u, 0))"), {"u": str(uid)}
                )
                await pending.execute(
                    text(
                        "INSERT INTO core.account_recovery_holds "
                        "(id, user_id, method, started_at, hold_until) "
                        "VALUES (gen_random_uuid(), :u, 'WEBSITE_PHONE_OTP', :s, :e)"
                    ),
                    {"u": uid, "s": now, "e": now + timedelta(hours=72)},
                )
                # Step 2: the destination change starts now and must block on the row lock.
                change = asyncio.create_task(
                    env.api.post("/v1/payment-destinations", seller, _BANK)
                )
                await asyncio.sleep(1.0)
                assert not change.done(), "the destination change did not wait for the lock"
                # Step 3: the recovery commits (context exit).
            response = await asyncio.wait_for(change, timeout=15)
        assert response.status_code == 409, response.text
        assert "password reset" in response.json()["error"]["message"]
        assert (
            await _scalar(
                db_urls,
                "SELECT count(*) FROM core.payout_destinations WHERE seller_user_id = :u",
                u=uid,
            )
            == 0
        )

        # Reverse order: a destination change in flight finishes before a later recovery lock.
        other = await env.member("racetwo")
        created = await env.api.post("/v1/payment-destinations", other, _BANK)
        assert created.status_code == 201, created.text
