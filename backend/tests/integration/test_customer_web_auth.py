"""The website's registration and sign-in with Google/Firebase Phone Authentication (owner D-131
as amended by D-133). The tokens are Firebase Auth emulator tokens checked by the real verifier
the app uses: no SMS is ever sent, and no other SMS provider exists."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest

from strading.api.main import create_api_app
from tests.conftest import make_settings
from tests.integration.auth_helpers import (
    AuthApi,
    api_client,
    bearer,
    build_app,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NEW = "+919876500011"
OTHER = "+919876500022"
STRONG = "Plum7harbour!Kite"


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with (
        database(db_urls.app, pool_size=20) as db,
        api_client(build_app(db, public_site_enabled=True)) as client,
    ):
        yield client


async def _scalar(db_urls: DbUrls, sql: str, **params: object) -> Any:
    return (await execute(db_urls.migrator, sql, params))[0][0]


async def _ticket(api: AuthApi, phone: str, **claims: Any) -> httpx2.Response:
    return await api.client.post(
        "/v1/web/auth/register/verify-phone",
        json={"firebase_id_token": emulator_token(phone, **claims)},
    )


async def _register(
    api: AuthApi,
    ticket: str,
    username: str,
    password: str = STRONG,
    confirmation: str | None = None,
    referral_confirmation: str | None = None,
) -> httpx2.Response:
    return await api.client.post(
        "/v1/web/auth/register",
        json={
            "signup_ticket": ticket,
            "username": username,
            "password": password,
            "password_confirmation": password if confirmation is None else confirmation,
            "referral_confirmation": referral_confirmation,
        },
    )


async def _web_sign_up(api: AuthApi, phone: str, username: str) -> None:
    ticket = await _ticket(api, phone)
    assert ticket.status_code == 200, ticket.text
    registered = await _register(api, ticket.json()["data"]["signup_ticket"], username)
    assert registered.status_code == 201, registered.text


async def _sign_in(
    api: AuthApi, phone: str, password: str = STRONG, **claims: Any
) -> httpx2.Response:
    return await api.client.post(
        "/v1/web/auth/sign-in",
        json={"firebase_id_token": emulator_token(phone, **claims), "password": password},
    )


# ---- registration ------------------------------------------------------------------------
async def test_a_new_customer_registers_with_a_firebase_verified_phone(
    api: AuthApi, db_urls: DbUrls
) -> None:
    ticket = await _ticket(api, NEW, uid="firebase-uid-new")
    assert ticket.status_code == 200, ticket.text
    registered = await _register(api, ticket.json()["data"]["signup_ticket"], "webcustomer")
    assert registered.status_code == 201, registered.text
    assert registered.json()["data"] == {"registered": True, "app_download_url": None}
    assert "$argon2" not in registered.text
    user_id = await _scalar(db_urls, "SELECT id FROM core.users WHERE username = 'webcustomer'")
    stored = await execute(
        db_urls.migrator,
        "SELECT password_hash, algorithm, source FROM core.user_passwords WHERE user_id = :u",
        {"u": user_id},
    )
    assert stored[0][0].startswith("$argon2id$")
    assert STRONG not in stored[0][0]
    assert stored[0][1:] == ("argon2id", "REGISTRATION")
    # The same identity as an app account: the Firebase UID, provider FIREBASE_PHONE.
    identity = await execute(
        db_urls.migrator,
        "SELECT provider, provider_subject FROM core.user_auth_identities WHERE user_id = :u",
        {"u": user_id},
    )
    assert identity == [("FIREBASE_PHONE", "firebase-uid-new")]
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_sessions") == 0  # no session


async def test_a_website_customer_signs_in_to_the_app_with_the_phone_code(
    api: AuthApi, db_urls: DbUrls
) -> None:
    """Website registration never locks anyone out of the app (D-044 phone-code sign-in)."""
    await _web_sign_up(api, NEW, "webthenapp")
    signed = await api.sign_in(NEW)
    assert signed["user"]["username"] == "webthenapp"
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1


async def test_an_existing_customer_never_gets_a_second_account(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await api.sign_up(NEW, "appcustomer")  # an existing Android OTP-only account
    again = await _ticket(api, NEW)
    assert again.status_code == 409
    assert "already exists" in again.json()["error"]["message"]
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1


async def test_concurrent_registrations_for_one_phone_create_exactly_one_account(
    api: AuthApi, db_urls: DbUrls
) -> None:
    tickets = [(await _ticket(api, NEW)).json()["data"]["signup_ticket"] for _ in range(3)]
    results = await asyncio.gather(
        *(_register(api, ticket, f"racer_{n}") for n, ticket in enumerate(tickets))
    )
    assert sorted(r.status_code for r in results) == [201, 409, 409]
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1


async def test_weak_passwords_and_mismatches_are_refused_and_the_ticket_survives(
    api: AuthApi, db_urls: DbUrls
) -> None:
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    for password, confirmation in (
        ("short1", None),
        ("password12345", None),
        ("9876500011abc", None),  # the phone number
        ("abcdefghijk1", None),  # a keyboard run
        (STRONG, STRONG + "x"),  # confirmation checked on the server
    ):
        refused = await _register(api, ticket, "careful", password, confirmation)
        assert refused.status_code == 422, (password, refused.text)
    assert (await _register(api, ticket, "careful")).status_code == 201
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1


async def test_a_ticket_works_once(api: AuthApi) -> None:
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    assert (await _register(api, ticket, "onceonly")).status_code == 201
    again = await _register(api, ticket, "twiceonly")
    assert again.json()["error"]["code"] == "SIGNUP_TICKET_INVALID"


# ---- Firebase ID-token verification ------------------------------------------------------
@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-project"},
        {"iss": "https://securetoken.google.com/another-project"},
        {"exp": 1},
        {"firebase": {"sign_in_provider": "password"}},
        {"phone_number": None},
    ],
)
async def test_tokens_from_another_project_provider_or_without_a_phone_are_refused(
    api: AuthApi, db_urls: DbUrls, claims: dict[str, Any]
) -> None:
    assert (await _ticket(api, NEW, **claims)).status_code == 401
    assert (await _sign_in(api, NEW, **claims)).status_code == 401
    assert await _scalar(db_urls, "SELECT count(*) FROM core.auth_challenges") == 0


async def test_a_forged_or_stale_token_is_refused(api: AuthApi) -> None:
    forged = await api.client.post(
        "/v1/web/auth/register/verify-phone", json={"firebase_id_token": "forged.token.value"}
    )
    assert forged.status_code == 401
    old = datetime.now(UTC) - timedelta(minutes=10)  # a sign-in older than the 5-minute window
    assert (await _ticket(api, NEW, auth_time=old)).status_code == 401


async def test_the_phone_comes_only_from_the_token(api: AuthApi, db_urls: DbUrls) -> None:
    response = await api.client.post(
        "/v1/web/auth/register/verify-phone",
        json={"firebase_id_token": emulator_token(NEW), "phone": OTHER},
    )
    assert response.status_code == 422  # unknown fields are refused, never trusted
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    assert (await _register(api, ticket, "tokenphone")).status_code == 201
    last4 = await _scalar(db_urls, "SELECT phone_last4 FROM core.users")
    assert last4 == NEW[-4:]


# ---- referral ----------------------------------------------------------------------------
async def _referrer_code(api: AuthApi) -> str:
    account = await api.sign_up("+919811100099", "referrer_one")
    response = await api.client.get("/v1/referral/code", headers=bearer(account.access_token))
    assert response.status_code == 200, response.text
    return str(response.json()["data"]["code"])


async def test_a_confirmed_referral_is_recorded(api: AuthApi, db_urls: DbUrls) -> None:
    code = await _referrer_code(api)
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    preview = await api.client.post(
        "/v1/web/auth/referral-preview", json={"signup_ticket": ticket, "referral_code": code}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["referrer_display"] != "referrer_one"  # masked
    confirmation = preview.json()["data"]["referral_confirmation"]
    registered = await _register(api, ticket, "referred_one", referral_confirmation=confirmation)
    assert registered.status_code == 201, registered.text
    linked = await _scalar(
        db_urls,
        "SELECT count(*) FROM core.referrals r JOIN core.users u "
        "ON u.id = r.referred_user_id WHERE u.username = 'referred_one'",
    )
    assert linked == 1


async def test_referral_tampering_is_refused(api: AuthApi, db_urls: DbUrls) -> None:
    code = await _referrer_code(api)
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    invalid = await api.client.post(
        "/v1/web/auth/referral-preview",
        json={"signup_ticket": ticket, "referral_code": "REF-AAAAAAAAAAAA"},
    )
    assert invalid.status_code in (404, 409, 422)
    other_ticket = (await _ticket(api, OTHER)).json()["data"]["signup_ticket"]
    foreign = await api.client.post(
        "/v1/web/auth/referral-preview", json={"signup_ticket": other_ticket, "referral_code": code}
    )
    stolen = foreign.json()["data"]["referral_confirmation"]
    assert (
        await _register(api, ticket, "tamperer", referral_confirmation=stolen)
    ).status_code >= 400
    forged = "ro_" + "A" * 43
    assert (
        await _register(api, ticket, "tamperer", referral_confirmation=forged)
    ).status_code >= 400
    assert (await _register(api, ticket, "tamperer")).status_code == 201
    assert await _scalar(db_urls, "SELECT count(*) FROM core.referrals") == 0


# ---- existing-customer website sign-in -----------------------------------------------------
async def test_an_existing_customer_signs_in_on_the_website(api: AuthApi, db_urls: DbUrls) -> None:
    await _web_sign_up(api, NEW, "webuser")
    ok = await _sign_in(api, NEW)
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"] == {"verified": True, "app_download_url": None}
    wrong = await _sign_in(api, NEW, "Wrong7harbour!Kite")
    assert wrong.status_code == 401
    unknown = await _sign_in(api, OTHER)
    assert unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_sessions") == 0


async def test_an_app_only_customer_is_never_blocked_and_cannot_claim_a_password(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await api.sign_up(NEW, "apponly")
    response = await _sign_in(api, NEW)
    assert response.status_code == 409  # told the account is app-only; nothing is set
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 0
    # The app's phone-code sign-in still works for this account.
    assert (await api.sign_in(NEW))["user"]["username"] == "apponly"


async def test_website_sign_in_attempts_are_limited_per_phone(api: AuthApi) -> None:
    await _web_sign_up(api, NEW, "limited")
    statuses = [(await _sign_in(api, NEW, "Wrong7harbour!Kite")).status_code for _ in range(10)]
    assert set(statuses) == {401}
    assert (await _sign_in(api, NEW)).status_code == 429


async def test_the_only_password_recovery_route_is_the_phone_code_one(api: AuthApi) -> None:
    """Owner decision Q-072 (2026-11-15): one website route, phone code plus hold; nothing else."""
    app = create_api_app(make_settings(public_site_enabled=True))
    paths = set(app.openapi()["paths"])
    assert "/v1/web/auth/sign-in" in paths  # the list really holds the website routes
    recovery = {p for p in paths if any(w in p for w in ("reset", "forgot", "recover"))}
    assert recovery == {"/v1/web/auth/password/recover"}
    for path in ("/v1/web/auth/reset", "/v1/web/auth/forgot", "/v1/auth/password/reset"):
        assert (await api.client.post(path, json={})).status_code in (404, 405)


@pytest.mark.parametrize("flag", [{}, {"public_site_enabled": False}], ids=["unset", "false"])
async def test_with_the_site_off_a_genuine_firebase_token_reaches_nothing(
    db_urls: DbUrls, flag: dict[str, Any]
) -> None:
    """One switch for the whole feature: off or unset, the website's API is not registered, so
    even a genuine Firebase phone token earns no ticket, password or account there, while the
    app's own sign-up keeps working with the same kind of token."""
    async with (
        database(db_urls.app, pool_size=5) as db,
        api_client(build_app(db, **flag)) as off,
    ):
        assert (await off.client.get("/v1/web/auth/config")).status_code == 404
        token = emulator_token(NEW)
        for path, body in (
            ("/v1/web/auth/register/verify-phone", {"firebase_id_token": token}),
            ("/v1/web/auth/sign-in", {"firebase_id_token": token, "password": STRONG}),
            (
                "/v1/web/auth/password/recover",
                {"firebase_id_token": token, "password": STRONG, "password_confirmation": STRONG},
            ),
            (
                "/v1/web/auth/referral-preview",
                {"signup_ticket": "sut_example", "referral_code": "REF-ABCDEFGHJKMN"},
            ),
            (
                "/v1/web/auth/register",
                {
                    "signup_ticket": "sut_example",
                    "username": "webcustomer",
                    "password": STRONG,
                    "password_confirmation": STRONG,
                    "referral_confirmation": None,
                },
            ),
        ):
            assert (await off.client.post(path, json=body)).status_code == 404, path
        assert await _scalar(db_urls, "SELECT count(*) FROM core.auth_challenges") == 0
        assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 0
        assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 0

        # The Android app's phone-code sign-up is untouched by the switch.
        await off.sign_up(OTHER, "appcustomer")
        assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 1
        assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 0


async def test_enabled_routes_keep_strict_validation_and_token_checks(api: AuthApi) -> None:
    """Switching the website on adds nothing but the routes themselves: bodies are still strict
    and a string that is not a Firebase ID token still proves nothing."""
    bodies: dict[str, dict[str, Any]] = {
        "/v1/web/auth/register/verify-phone": {"firebase_id_token": "x.y.z"},
        "/v1/web/auth/referral-preview": {
            "signup_ticket": "sut_example",
            "referral_code": "REF-ABCDEFGHJKMN",
        },
        "/v1/web/auth/register": {
            "signup_ticket": "sut_example",
            "username": "webcustomer",
            "password": STRONG,
            "password_confirmation": STRONG,
            "referral_confirmation": None,
        },
        "/v1/web/auth/sign-in": {"firebase_id_token": "x.y.z", "password": STRONG},
        "/v1/web/auth/password/recover": {
            "firebase_id_token": "x.y.z",
            "password": STRONG,
            "password_confirmation": STRONG,
        },
    }
    for path, body in bodies.items():
        assert (await api.client.post(path, json={})).status_code == 422, path
        # An unknown field, such as a phone number typed by the caller, is refused outright.
        unknown = await api.client.post(path, json={**body, "phone": NEW})
        assert unknown.status_code == 422, path
    for path in (
        "/v1/web/auth/register/verify-phone",
        "/v1/web/auth/sign-in",
        "/v1/web/auth/password/recover",
    ):
        forged = await api.client.post(path, json=bodies[path])
        assert forged.status_code == 401, path
        assert forged.json()["error"]["code"] == "UNAUTHENTICATED"
    # A ticket the server never issued registers nobody.
    invalid = await api.client.post("/v1/web/auth/register", json=bodies["/v1/web/auth/register"])
    assert invalid.status_code == 401
    assert invalid.json()["error"]["code"] == "SIGNUP_TICKET_INVALID"


async def test_a_full_hashing_pool_is_a_calm_503_and_nothing_is_lost(
    api: AuthApi, db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F6 end to end: when the bounded Argon2 pool is full, registration and sign-in answer 503
    with Retry-After and no internal detail; the sign-up ticket survives, no account or password
    row is written, and the same request succeeds once capacity is back."""
    from strading.customer_auth import passwords  # noqa: PLC0415 - patched below

    real_hash, real_verify = passwords.hash_password, passwords.verify_password

    async def full(*_: object) -> str:
        raise passwords.PasswordWorkOverloaded

    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    monkeypatch.setattr(passwords, "hash_password", full)
    busy = await _register(api, ticket, "busycustomer")
    assert busy.status_code == 503
    assert busy.headers["retry-after"] == "2"
    assert busy.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "argon2" not in busy.text.lower()
    assert "traceback" not in busy.text.lower()
    assert await _scalar(db_urls, "SELECT count(*) FROM core.users") == 0
    assert await _scalar(db_urls, "SELECT count(*) FROM core.user_passwords") == 0

    monkeypatch.setattr(passwords, "hash_password", real_hash)
    assert (await _register(api, ticket, "busycustomer")).status_code == 201  # ticket survived

    monkeypatch.setattr(passwords, "verify_password", full)
    busy_sign_in = await _sign_in(api, NEW)
    assert busy_sign_in.status_code == 503
    assert busy_sign_in.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    monkeypatch.setattr(passwords, "verify_password", real_verify)
    assert (await _sign_in(api, NEW)).status_code == 200


async def test_each_request_hashes_or_verifies_exactly_once_through_the_pool(
    api: AuthApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression guard (PR #8 review): a registration performs exactly one Argon2 hash and a
    sign-in exactly one verification, and every one of them runs inside the bounded pool."""
    from strading.customer_auth import passwords  # noqa: PLC0415 - patched below

    pool = passwords.hash_capacity()
    real_run = pool.run
    calls: list[str] = []

    async def counted(fn: Any, *args: object) -> Any:
        calls.append(getattr(fn, "__name__", repr(fn)))
        return await real_run(fn, *args)

    monkeypatch.setattr(pool, "run", counted)
    ticket = (await _ticket(api, NEW)).json()["data"]["signup_ticket"]
    assert calls == []  # verifying the phone does no password work
    assert (await _register(api, ticket, "oncehashed")).status_code == 201
    assert calls == ["hash"]
    assert (await _sign_in(api, NEW)).status_code == 200
    assert calls == ["hash", "_verify"]
    assert (await _sign_in(api, NEW, password=STRONG + "x")).status_code == 401
    assert calls == ["hash", "_verify", "_verify"]
