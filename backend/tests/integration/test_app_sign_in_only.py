"""Owner decision D-143 (2026-11-18): the customer app only signs in.

New members register on the STrading website. With app registration off (every real
environment), a number with no account is refused BEFORE any code is sent: the app's sign-in
start, the website's sign-in and its "Forgot password" all ask first. The app's own
registration route is refused, so a website sign-up ticket cannot create an account there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from strading.auth.tokens import LOGIN_NONCE_PREFIX, hash_secret, new_secret
from tests.integration.auth_helpers import (
    INTEGRITY,
    AuthApi,
    api_client,
    build_app,
    client_info,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.test_customer_web_auth import _register, _ticket

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

UNKNOWN = "+919876501431"
WEB_MEMBER = "+919876501432"
LATE = "+919876501433"
TICKET_ONLY = "+919876501434"
CHECK_UNKNOWN = "+919876501435"


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with (
        database(db_urls.app, pool_size=20) as db,
        api_client(
            build_app(db, public_site_enabled=True, app_registration_enabled=False)
        ) as client,
    ):
        yield client


async def _scalar(db_urls: DbUrls, sql: str, **params: object) -> Any:
    return (await execute(db_urls.migrator, sql, params))[0][0]


async def _nonces(db_urls: DbUrls) -> int:
    return int(
        await _scalar(
            db_urls, "SELECT count(*) FROM core.auth_challenges WHERE kind = 'LOGIN_NONCE'"
        )
    )


async def _web_member(api: AuthApi, phone: str, username: str) -> None:
    ticket = await _ticket(api, phone)
    assert ticket.status_code == 200, ticket.text
    done = await _register(api, ticket.json()["data"]["signup_ticket"], username)
    assert done.status_code == 201, done.text


async def test_the_app_refuses_a_number_without_an_account_before_any_code(
    api: AuthApi, db_urls: DbUrls
) -> None:
    before = await _nonces(db_urls)
    response = await api.client.post("/v1/auth/start", json={"phone": UNKNOWN}, headers=INTEGRITY)
    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert error["code"] == "PHONE_NOT_REGISTERED"
    assert "register on the STrading website" in error["message"]
    assert await _nonces(db_urls) == before, "no sign-in challenge, so the app sends no SMS"


async def test_a_website_member_signs_in_to_the_app(api: AuthApi) -> None:
    await _web_member(api, WEB_MEMBER, "d143_web_member")
    data = await api.sign_in(WEB_MEMBER)
    assert data["user"]["username"] == "d143_web_member"


async def test_the_app_registration_route_is_refused(api: AuthApi, db_urls: DbUrls) -> None:
    ticket = await _ticket(api, TICKET_ONLY)  # a website sign-up ticket for a new number
    assert ticket.status_code == 200, ticket.text
    response = await api.client.post(
        "/v1/auth/register",
        json={
            "signup_ticket": ticket.json()["data"]["signup_ticket"],
            "username": "d143_app_signup",
            "client": client_info(),
        },
        headers=INTEGRITY,
    )
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "PHONE_NOT_REGISTERED"
    created = await _scalar(
        db_urls, "SELECT count(*) FROM core.users WHERE username = 'd143_app_signup'"
    )
    assert created == 0


async def test_verify_never_offers_registration(api: AuthApi, db_urls: DbUrls) -> None:
    """A valid sign-in challenge for a number with no account (for example one issued before
    the switch) still cannot lead to registration: verify refuses it."""
    nonce = new_secret(LOGIN_NONCE_PREFIX)
    await execute(
        db_urls.migrator,
        "INSERT INTO core.auth_challenges (id, kind, secret_hash, phone_lookup_hash, "
        "phone_hmac_key_version, expires_at) VALUES (gen_random_uuid(), 'LOGIN_NONCE', :secret, "
        ":lookup, 1, now() + interval '10 minutes')",
        {"secret": hash_secret(nonce), "lookup": api.services.vault.lookup_hash(LATE)},
    )
    response = await api.client.post(
        "/v1/auth/verify",
        json={"firebase_id_token": emulator_token(LATE), "nonce": nonce, "client": client_info()},
        headers=INTEGRITY,
    )
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "PHONE_NOT_REGISTERED"
    tickets = await _scalar(
        db_urls,
        "SELECT count(*) FROM core.auth_challenges WHERE kind = 'SIGNUP_TICKET' "
        "AND phone_lookup_hash = :lookup",
        lookup=api.services.vault.lookup_hash(LATE),
    )
    assert tickets == 0, "no sign-up ticket is ever issued to the app"


async def test_the_website_checks_the_number_before_sign_in_and_recovery(api: AuthApi) -> None:
    await _web_member(api, "+919876501436", "d143_web_check")
    known = await api.client.post("/v1/web/auth/phone-check", json={"phone": "+919876501436"})
    assert known.status_code == 200, known.text
    assert known.json()["data"] == {"registered": True}
    assert known.headers["cache-control"] == "no-store"

    unknown = await api.client.post("/v1/web/auth/phone-check", json={"phone": CHECK_UNKNOWN})
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["error"]["code"] == "PHONE_NOT_REGISTERED"

    bad = await api.client.post("/v1/web/auth/phone-check", json={"phone": "12"})
    assert bad.status_code == 422, bad.text


async def test_the_website_check_is_limited_per_phone(api: AuthApi) -> None:
    phone = "+919876501437"
    codes = []
    for _ in range(7):
        response = await api.client.post("/v1/web/auth/phone-check", json={"phone": phone})
        codes.append(response.status_code)
    assert codes[:5] == [404] * 5
    assert codes[5:] == [429, 429], "the same number cannot be tested again and again"
