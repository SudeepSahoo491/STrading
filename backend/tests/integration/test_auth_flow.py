"""Sign-in and sign-up against real PostgreSQL (PDF §3; D-005, D-043).

Covers: the start/verify/register flow, one account per phone (including a race), the
case-insensitive username race, nonces and sign-up tickets being single-use and bound to
the phone, phone-format equivalence, identical ``start`` answers, audit rows, the
new-device outbox event and the integrity gate.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from strading.audit.verify import verify_audit_chain
from tests.integration.auth_helpers import (
    INTEGRITY,
    AuthApi,
    api_client,
    bearer,
    build_app,
    client_info,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE = "+919876543210"
BOB = "+919812345678"
CAROL = "+919900112233"


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with database(db_urls.app, pool_size=20) as db, api_client(build_app(db)) as client:
        yield client


async def _count(db_urls: DbUrls, table: str) -> int:
    return int((await execute(db_urls.migrator, f"SELECT count(*) FROM core.{table}"))[0][0])


async def test_new_phone_gets_a_ticket_and_no_account_until_register(
    api: AuthApi, db_urls: DbUrls
) -> None:
    response = await api.verify(ALICE)
    data = response.json()["data"]

    assert data["outcome"] == "REGISTRATION_REQUIRED"
    assert data["signup_ticket"].startswith("st_")
    assert await _count(db_urls, "users") == 0

    created = await api.register(data["signup_ticket"], "SudeepDev")
    assert created.status_code == 201
    body = created.json()["data"]
    assert body["outcome"] == "SIGNED_IN"
    assert body["user"]["username"] == "SudeepDev"
    assert body["user"]["phone_last4"] == "3210"
    assert body["user"]["public_id"].startswith("USR-")
    # D-099: no time-based expiry for the refresh token (persistent sign-in).
    assert body["tokens"]["refresh_token_expires_in"] is None
    assert "9876543210" not in created.text  # only the last four digits ever leave
    assert created.headers["Cache-Control"] == "no-store"
    assert await _count(db_urls, "users") == 1

    me = await api.client.get("/v1/me", headers=bearer(body["tokens"]["access_token"]))
    assert me.status_code == 200
    assert me.json()["data"]["username"] == "SudeepDev"


async def test_existing_phone_signs_in_to_the_same_account(api: AuthApi, db_urls: DbUrls) -> None:
    alice = await api.sign_up(ALICE, "alice")

    again = await api.sign_in(ALICE, installation=alice.installation)

    assert again["user"]["public_id"] == alice.public_id
    assert await _count(db_urls, "users") == 1
    assert await _count(db_urls, "user_sessions") == 2  # the first one is now revoked (D-076)


async def test_phone_formats_map_to_one_lookup_hash(api: AuthApi, db_urls: DbUrls) -> None:
    for variant in ("+91 98765 43210", "098765 43210", "9876543210", "91-98765-43210"):
        await api.start(variant)

    hashes = await execute(
        db_urls.migrator, "SELECT DISTINCT phone_lookup_hash FROM core.auth_challenges"
    )
    assert len(hashes) == 1


async def test_start_answers_identically_for_known_and_unknown_phones(api: AuthApi) -> None:
    await api.sign_up(ALICE, "alice")

    known = await api.client.post("/v1/auth/start", json={"phone": ALICE}, headers=INTEGRITY)
    unknown = await api.client.post("/v1/auth/start", json={"phone": BOB}, headers=INTEGRITY)

    assert known.status_code == unknown.status_code == 200
    assert known.json()["data"].keys() == unknown.json()["data"].keys()
    assert (
        known.json()["data"]["expires_in_seconds"] == unknown.json()["data"]["expires_in_seconds"]
    )


@pytest.mark.parametrize("phone", ["+14155552671", "12345", "not-a-phone"])
async def test_start_rejects_invalid_or_foreign_numbers_without_echoing(
    api: AuthApi, phone: str
) -> None:
    response = await api.client.post("/v1/auth/start", json={"phone": phone}, headers=INTEGRITY)

    assert response.status_code == 422
    assert response.json()["error"]["details"] == [{"loc": "body.phone", "type": "phone_invalid"}]
    assert phone not in response.text


async def test_a_nonce_works_once_and_only_for_its_phone(api: AuthApi) -> None:
    nonce = await api.start(ALICE)
    body = {"nonce": nonce, "client": client_info()}

    wrong_phone = await api.client.post(
        "/v1/auth/verify",
        json={**body, "firebase_id_token": emulator_token(BOB)},
        headers=INTEGRITY,
    )
    first = await api.client.post(
        "/v1/auth/verify",
        json={**body, "firebase_id_token": emulator_token(ALICE)},
        headers=INTEGRITY,
    )
    second = await api.client.post(
        "/v1/auth/verify",
        json={**body, "firebase_id_token": emulator_token(ALICE)},
        headers=INTEGRITY,
    )

    assert wrong_phone.status_code == 401
    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_an_expired_nonce_is_rejected(api: AuthApi) -> None:
    nonce = await api.start(ALICE)
    real_clock = api.services.clock
    api.services.clock = lambda: real_clock() + timedelta(minutes=11)

    response = await api.client.post(
        "/v1/auth/verify",
        json={"nonce": nonce, "client": client_info(), "firebase_id_token": emulator_token(ALICE)},
        headers=INTEGRITY,
    )

    assert response.status_code == 401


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
async def test_invalid_identity_tokens_are_rejected(api: AuthApi, claims: dict[str, Any]) -> None:
    response = await api.verify(ALICE, token=emulator_token(ALICE, **claims))

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_a_ticket_cannot_be_reused(api: AuthApi) -> None:
    ticket = await api.ticket(ALICE)

    assert (await api.register(ticket, "alice")).status_code == 201
    reused = await api.register(ticket, "alice_two")

    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "SIGNUP_TICKET_INVALID"


async def test_an_expired_ticket_is_rejected(api: AuthApi) -> None:
    ticket = await api.ticket(ALICE)
    real_clock = api.services.clock
    api.services.clock = lambda: real_clock() + timedelta(minutes=11)

    response = await api.register(ticket, "alice")

    assert response.json()["error"]["code"] == "SIGNUP_TICKET_INVALID"


async def test_reserved_usernames_are_refused_and_keep_the_ticket(
    api: AuthApi, db_urls: DbUrls
) -> None:
    """Q-039: impersonating names are refused after normalization, with the same answer as a
    taken name (the list is never revealed), before the sign-up ticket is consumed."""
    ticket = await api.ticket(BOB)
    for name in ("admin", "Adm1n", "STrading_Support", "the_moderator", "official_team", "r00t"):
        refused = await api.register(ticket, name)
        assert refused.status_code == 409, name
        error = refused.json()["error"]
        assert error["code"] == "USERNAME_UNAVAILABLE"
        assert "admin" not in str(error).lower().replace(name.lower(), "")  # no list echoed
    assert await _count(db_urls, "users") == 0
    accepted = await api.register(ticket, "BobTrader")
    assert accepted.status_code == 201, accepted.text


async def test_registration_fails_closed_without_the_reserved_name_policy(
    api: AuthApi, db_urls: DbUrls
) -> None:
    from tests.integration.product_helpers import withdraw_policy  # noqa: PLC0415

    await withdraw_policy(db_urls, "usernames.reserved")
    response = await api.register(await api.ticket(BOB), "BobTrader")
    assert response.status_code == 503
    assert await _count(db_urls, "users") == 0


async def test_taken_username_is_case_insensitive_and_keeps_the_ticket(
    api: AuthApi, db_urls: DbUrls
) -> None:
    await api.sign_up(ALICE, "SudeepDev")
    ticket = await api.ticket(BOB)

    taken = await api.register(ticket, "sudeepdev")
    retry = await api.register(ticket, "BobTrader")

    assert taken.status_code == 409
    assert taken.json()["error"]["code"] == "USERNAME_UNAVAILABLE"
    assert retry.status_code == 201
    assert await _count(db_urls, "users") == 2


@pytest.mark.parametrize(
    "username",
    [
        "ab",
        "a" * 31,
        "1alice",
        "_alice",
        "alice!",
        "ali ce",
        "élodie",
        "\N{KELVIN SIGN}elvin",
        "alice\n",
    ],
)
async def test_invalid_usernames_are_rejected(api: AuthApi, username: str) -> None:
    response = await api.register(await api.ticket(ALICE), username)

    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["loc"] == "body.username"


async def test_concurrent_sign_ups_for_one_phone_create_exactly_one_account(
    api: AuthApi, db_urls: DbUrls
) -> None:
    tickets = [await api.ticket(ALICE) for _ in range(5)]  # the per-phone start limit is 5/h

    responses = await asyncio.gather(
        *(api.register(ticket, f"alice_{n}") for n, ticket in enumerate(tickets))
    )

    codes = sorted(r.status_code for r in responses)
    assert codes == [201, 409, 409, 409, 409]
    assert {r.json()["error"]["code"] for r in responses if r.status_code == 409} == {
        "CONFLICT_STATE"
    }
    assert await _count(db_urls, "users") == 1


async def test_concurrent_case_variant_usernames_create_exactly_one(
    api: AuthApi, db_urls: DbUrls
) -> None:
    phones = [ALICE, BOB, CAROL, "+919811122233"]
    tickets = [await api.ticket(phone) for phone in phones]
    names = ["TradeKing", "tradeking", "TRADEKING", "tRaDeKiNg"]

    responses = await asyncio.gather(
        *(api.register(ticket, name) for ticket, name in zip(tickets, names, strict=True))
    )

    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409]
    assert await _count(db_urls, "users") == 1


async def test_a_new_device_sign_in_emits_an_event_and_is_audited(
    api: AuthApi, db_urls: DbUrls
) -> None:
    alice = await api.sign_up(ALICE, "alice")
    await api.sign_in(ALICE, installation=alice.installation)  # same device: no event
    await api.sign_in(ALICE, installation=uuid.uuid4())  # new device

    events = await execute(
        db_urls.migrator,
        "SELECT aggregate_id, event_type FROM ops.outbox_events ORDER BY created_at",
    )
    # Each sign-in also replaces the previous session (one per account, D-076 item 6).
    assert sorted(events) == [
        (alice.public_id, "user.new_device_sign_in"),
        (alice.public_id, "user.session_replaced"),
        (alice.public_id, "user.session_replaced"),
    ]
    actions = await execute(
        db_urls.migrator,
        "SELECT action FROM audit.audit_logs WHERE actor_id = :a ORDER BY chain_position",
        {"a": alice.public_id},
    )
    assert [a[0] for a in actions] == [
        "account.created",
        "auth.login",
        "auth.session_replaced",
        "auth.login",
        "auth.session_replaced",
        "auth.login",
    ]

    engine = create_async_engine(db_urls.admin)
    try:
        async with engine.connect() as connection, AsyncSession(connection) as session:
            assert (await verify_audit_chain(session)).ok
    finally:
        await engine.dispose()


async def test_audit_snapshots_hold_no_phone_or_secret(api: AuthApi, db_urls: DbUrls) -> None:
    alice = await api.sign_up(ALICE, "alice")

    rows = await execute(db_urls.migrator, "SELECT audit_logs::text FROM audit.audit_logs")
    dump = " ".join(r[0] for r in rows)
    assert "9876543210" not in dump
    assert alice.refresh_token not in dump
    assert alice.access_token not in dump


@pytest.mark.parametrize(
    "path", ["/v1/auth/start", "/v1/auth/verify", "/v1/auth/register", "/v1/auth/refresh"]
)
@pytest.mark.parametrize("headers", [{}, {"X-Integrity-Token": "forged"}])
async def test_sign_in_endpoints_require_a_passing_integrity_verdict(
    api: AuthApi, path: str, headers: dict[str, str]
) -> None:
    response = await api.client.post(path, json={}, headers=headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "INTEGRITY_CHECK_FAILED"


async def test_start_is_rate_limited_per_phone_with_retry_after(api: AuthApi) -> None:
    for _ in range(5):
        await api.start(ALICE)

    limited = await api.client.post("/v1/auth/start", json={"phone": ALICE}, headers=INTEGRITY)

    assert limited.status_code == 429
    error = limited.json()["error"]
    assert error["code"] == "RATE_LIMITED"
    assert 0 < error["retry_after_seconds"] <= 3600
    assert limited.headers["Retry-After"] == str(error["retry_after_seconds"])
    # Another phone is unaffected.
    assert (
        await api.client.post("/v1/auth/start", json={"phone": BOB}, headers=INTEGRITY)
    ).status_code == 200


async def test_unknown_fields_are_rejected(api: AuthApi) -> None:
    ticket = await api.ticket(ALICE)
    response = await api.client.post(
        "/v1/auth/register",
        json={
            "signup_ticket": ticket,
            "username": "alice",
            "client": client_info(),
            "status": "ACTIVE",
        },
        headers=INTEGRITY,
    )

    assert response.status_code == 422
