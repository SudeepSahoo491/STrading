"""Suspicious-session controls and blocked phones (B4, B5; owner decisions D-076 items 6 and 7;
D-077): one active session per account, integrity failure revokes, a network change is a signal
only, a phone change revokes every session, impossible travel and ASN need a provider (none
until P12), and a blocked phone gets the generic answer while a restricted account still signs
in."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx2
import pytest
from fastapi import FastAPI

from strading.accounts import phones
from strading.accounts import status as account_status
from strading.audit.writer import Actor
from strading.auth.network_intel import NetworkFacts
from strading.core.errors import AppError
from tests.integration.auth_helpers import (
    INTEGRITY,
    AuthApi,
    bearer,
    build_app,
    client_info,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.p8_helpers import ADMIN, SUPPORT, admin_session

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE = "+919876543210"
BOB = "+919812345678"


@dataclass
class Clients:
    app: FastAPI
    a: AuthApi
    b: AuthApi


@pytest.fixture
async def clients(db_urls: DbUrls) -> AsyncIterator[Clients]:
    """Two clients of one app on different coarse networks (10.1.1.0/24 and 10.2.2.0/24)."""
    async with database(db_urls.app, pool_size=10) as db:
        app = build_app(db)
        a = httpx2.ASGITransport(app=app, client=("10.1.1.5", 5000))
        b = httpx2.ASGITransport(app=app, client=("10.2.2.7", 5001))
        async with (
            httpx2.AsyncClient(transport=a, base_url="http://test") as client_a,
            httpx2.AsyncClient(transport=b, base_url="http://test") as client_b,
        ):
            services = app.state.auth_services
            yield Clients(app, AuthApi(client_a, services), AuthApi(client_b, services))


async def _events(db_urls: DbUrls) -> list[tuple[str, str | None, str | None]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT event_type, from_network, to_network FROM core.session_security_events "
        "ORDER BY created_at, id",
    )
    return [(r[0], r[1], r[2]) for r in rows]


async def _signals(db_urls: DbUrls) -> list[str]:
    rows = await execute(
        db_urls.migrator, "SELECT signal_code FROM core.fraud_signals ORDER BY created_at"
    )
    return [r[0] for r in rows]


async def test_concurrent_sign_ins_leave_one_active_session(
    clients: Clients, db_urls: DbUrls
) -> None:
    await clients.a.sign_up(ALICE, "alice")
    await asyncio.gather(*(clients.a.sign_in(ALICE, installation=uuid.uuid4()) for _ in range(4)))
    active = await execute(
        db_urls.migrator, "SELECT count(*) FROM core.user_sessions WHERE revoked_at IS NULL"
    )
    assert active == [(1,)]
    replaced = await execute(
        db_urls.migrator,
        "SELECT count(*) FROM core.user_sessions WHERE revoke_reason = 'REPLACED'",
    )
    assert replaced == [(4,)]


async def test_an_integrity_failure_revokes_the_session(clients: Clients, db_urls: DbUrls) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    failed = await clients.a.client.post(
        "/v1/auth/refresh",
        json={"refresh_token": alice.refresh_token},
        headers={"X-Integrity-Token": "tampered"},
    )
    assert failed.json()["error"]["code"] == "INTEGRITY_CHECK_FAILED"
    me = await clients.a.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    reasons = await execute(db_urls.migrator, "SELECT revoke_reason FROM core.user_sessions")
    assert reasons == [("SUSPICIOUS",)]
    assert [e[0] for e in await _events(db_urls)] == ["INTEGRITY_FAILED"]
    assert "SESSION_INTEGRITY_FAILED" in await _signals(db_urls)


async def test_a_missing_integrity_token_is_refused_without_revoking(
    clients: Clients, db_urls: DbUrls
) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    missing = await clients.a.client.post(
        "/v1/auth/refresh", json={"refresh_token": alice.refresh_token}
    )
    assert missing.json()["error"]["code"] == "INTEGRITY_CHECK_FAILED"
    me = await clients.a.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.status_code == 200
    assert (await clients.a.refresh(alice.refresh_token)).status_code == 200
    assert await _events(db_urls) == []


async def test_a_step_up_integrity_failure_revokes_the_session(
    clients: Clients, db_urls: DbUrls
) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    failed = await clients.a.client.post(
        "/v1/auth/step-up",
        json={"firebase_id_token": "irrelevant"},
        headers={**bearer(alice.access_token), "X-Integrity-Token": "tampered"},
    )
    assert failed.json()["error"]["code"] == "INTEGRITY_CHECK_FAILED"
    me = await clients.a.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.json()["error"]["code"] == "SESSION_REVOKED"


async def test_a_network_change_is_a_signal_never_a_revocation(
    clients: Clients, db_urls: DbUrls
) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    moved = await clients.b.refresh(alice.refresh_token)
    assert moved.status_code == 200  # still signed in
    tokens = moved.json()["data"]
    assert await _events(db_urls) == [("NETWORK_CHANGED", "10.1.1.0/24", "10.2.2.0/24")]
    assert "SESSION_NETWORK_CHANGED" in await _signals(db_urls)
    again = await clients.b.refresh(tokens["refresh_token"])
    assert again.status_code == 200
    assert len(await _events(db_urls)) == 1  # the same network again adds nothing
    # No provider until P12: impossible travel and ASN signals are unavailable, not invented.
    assert not [e for e in await _events(db_urls) if e[0] in {"IMPOSSIBLE_TRAVEL", "ASN_CHANGED"}]


async def test_a_provider_can_supply_travel_and_asn_signals(
    clients: Clients, db_urls: DbUrls
) -> None:
    class FakeIntel:
        async def lookup(self, ip: str) -> NetworkFacts | None:
            # Delhi on one ASN, New York on another: impossible within minutes.
            if ip.startswith("10.1."):
                return NetworkFacts(asn=64500, latitude=28.61, longitude=77.21)
            return NetworkFacts(asn=64501, latitude=40.71, longitude=-74.01)

    clients.app.state.auth_services.network_intel = FakeIntel()
    alice = await clients.a.sign_up(ALICE, "alice")
    assert (await clients.b.refresh(alice.refresh_token)).status_code == 200
    kinds = {e[0] for e in await _events(db_urls)}
    assert kinds == {"NETWORK_CHANGED", "ASN_CHANGED", "IMPOSSIBLE_TRAVEL"}
    me = await clients.b.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.status_code in {200, 401}  # signals only: nothing revoked by them
    reasons = await execute(db_urls.migrator, "SELECT revoke_reason FROM core.user_sessions")
    assert reasons == [(None,)]


async def test_a_phone_change_revokes_every_session(clients: Clients, db_urls: DbUrls) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    await execute(
        db_urls.migrator,
        "UPDATE core.users SET phone_lookup_hash = '\\xdeadbeef'::bytea WHERE public_id = :p",
        {"p": alice.public_id},
    )
    me = await clients.a.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    reasons = await execute(db_urls.migrator, "SELECT revoke_reason FROM core.user_sessions")
    assert reasons == [("PHONE_CHANGED",)]
    assert [e[0] for e in await _events(db_urls)] == ["PHONE_CHANGED"]
    audited = await execute(
        db_urls.migrator,
        "SELECT count(*) FROM audit.audit_logs WHERE action = 'auth.sessions_revoked_phone_change'",
    )
    assert audited == [(1,)]


async def test_a_blocked_phone_gets_the_generic_answer(clients: Clients, db_urls: DbUrls) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    await clients.a.sign_up(BOB, "bob")
    with pytest.raises(AppError) as denied:
        async with admin_session(db_urls) as session:
            await phones.block_phone(session, SUPPORT, user_public_id=alice.public_id, reason="x")
    assert denied.value.code.value == "FORBIDDEN"
    async with admin_session(db_urls) as session:
        await phones.block_phone(
            session, ADMIN, user_public_id=alice.public_id, reason="Account deactivated (test)"
        )
    # start answers identically for a blocked and an unblocked phone (enumeration resistance).
    started = [
        await clients.a.client.post("/v1/auth/start", json={"phone": p}, headers=INTEGRITY)
        for p in (ALICE, BOB)
    ]
    assert [s.status_code for s in started] == [200, 200]
    assert set(started[0].json()["data"]) == set(started[1].json()["data"])
    blocked = await clients.a.verify(ALICE)
    # The same answer as any failed verification (here: another phone's nonce).
    other_nonce = await clients.a.start(BOB)
    mismatch = await clients.a.client.post(
        "/v1/auth/verify",
        json={
            "firebase_id_token": emulator_token(ALICE),
            "nonce": other_nonce,
            "client": client_info(),
        },
        headers=INTEGRITY,
    )
    assert blocked.status_code == mismatch.status_code == 401
    assert {k: v for k, v in blocked.json()["error"].items() if k != "details"} == {
        k: v for k, v in mismatch.json()["error"].items() if k != "details"
    }
    async with admin_session(db_urls) as session:
        assert await phones.lift_phone_block(
            session, ADMIN, user_public_id=alice.public_id, reason="Reinstated"
        )
    assert (await clients.a.sign_in(ALICE))["user"]["public_id"] == alice.public_id


async def test_a_restricted_account_still_signs_in(clients: Clients, db_urls: DbUrls) -> None:
    alice = await clients.a.sign_up(ALICE, "alice")
    user = (
        await execute(
            db_urls.migrator,
            "SELECT id FROM core.users WHERE public_id = :p",
            {"p": alice.public_id},
        )
    )[0][0]
    async with admin_session(db_urls) as session:
        await account_status.restrict(
            session,
            user_id=user,
            source="BEHAVIOUR_FLOOR",
            case_type=None,
            case_id=None,
            reason="Behaviour review (test)",
            actor=Actor("SYSTEM", "system:test"),
        )
    signed_in = await clients.a.sign_in(ALICE)
    assert signed_in["user"]["status"] == "FROZEN"  # never phone-blocked (D-076 item 7)
