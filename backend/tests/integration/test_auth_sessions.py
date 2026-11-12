"""Sessions and authorization against real PostgreSQL (PDF §48, §50; D-005, D-042).

Covers: refresh rotation, reuse detection revoking the whole session, the 30-day lifetime
measured from each rotation, logout, the session list, revoking a session, object-level
authorization (IDOR), step-up, anonymous and forged access to every protected route, the
real idempotency principal, and phone numbers and secrets never reaching the logs.
"""

from __future__ import annotations

import asyncio
import io
import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.auth.dependencies import StepUpAuth, authenticated_principal
from strading.auth.tokens import (
    AccessClaims,
    AccessTokenIssuer,
    generate_signing_key_pem,
    load_signing_key,
)
from strading.core.envelope import SuccessEnvelope, success
from strading.core.logging_config import JsonFormatter
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from tests.integration.auth_helpers import (
    INTEGRITY,
    AuthApi,
    api_client,
    bearer,
    build_app,
    emulator_token,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute, set_user_status

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE = "+919876543210"
BOB = "+919812345678"
# The public sign-in endpoints; P7 adds the referral preview, which needs a sign-up ticket
# instead of a bearer token (D-069).
PUBLIC_ROUTES = {
    "/v1/auth/start",
    "/v1/auth/verify",
    "/v1/auth/register",
    "/v1/auth/refresh",
    "/v1/auth/referral-preview",
    "/v1/config/public",  # D-119: maintenance mode, read before sign-in
    # The public website (D-133): proved by a Firebase phone token, never a session.
    "/v1/web/auth/config",
    "/v1/web/auth/register/verify-phone",
    "/v1/web/auth/referral-preview",
    "/v1/web/auth/register",
    "/v1/web/auth/sign-in",
}


def _test_routes() -> APIRouter:
    router = APIRouter(prefix="/v1/__test__")

    @router.post("/sensitive")
    async def sensitive(auth: StepUpAuth) -> SuccessEnvelope[dict[str, str]]:
        return success({"user": auth.user_public_id})

    @router.post("/idempotent")
    async def idempotent(
        guard: Annotated[
            IdempotencyGuard, Depends(idempotency("test.probe", authenticated_principal))
        ],
    ) -> object:
        async def operation(_: AsyncSession) -> IdempotentOutcome:
            return IdempotentOutcome(201, {"probe": str(uuid.uuid4())})

        return await guard.run(operation)

    return router


@pytest.fixture
async def app(db_urls: DbUrls) -> AsyncIterator[FastAPI]:
    async with database(db_urls.app, pool_size=20) as db:
        application = build_app(db)
        application.include_router(_test_routes())
        yield application


@pytest.fixture
async def api(app: FastAPI) -> AsyncIterator[AuthApi]:
    async with api_client(app) as client:
        yield client


# ------------------------------------------------------------------ refresh and rotation
async def test_refresh_rotates_and_the_new_pair_works(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")

    rotated = await api.refresh(alice.refresh_token)

    assert rotated.status_code == 200
    tokens = rotated.json()["data"]
    assert tokens["refresh_token"] != alice.refresh_token
    assert rotated.headers["Cache-Control"] == "no-store"
    me = await api.client.get("/v1/me", headers=bearer(tokens["access_token"]))
    assert me.status_code == 200


async def test_reusing_a_rotated_refresh_token_revokes_the_whole_session(
    api: AuthApi, db_urls: DbUrls
) -> None:
    alice = await api.sign_up(ALICE, "alice")
    newer = (await api.refresh(alice.refresh_token)).json()["data"]

    replay = await api.refresh(alice.refresh_token)  # the stolen, already-rotated token

    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "SESSION_REVOKED"
    # The thief's replay also kills the legitimate newer tokens (same family).
    assert (await api.refresh(newer["refresh_token"])).json()["error"]["code"] == "SESSION_REVOKED"
    me = await api.client.get("/v1/me", headers=bearer(newer["access_token"]))
    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    reasons = await execute(db_urls.migrator, "SELECT revoke_reason FROM core.user_sessions")
    assert reasons == [("REFRESH_REUSE",)]
    audited = await execute(
        db_urls.migrator,
        "SELECT count(*) FROM audit.audit_logs WHERE action = 'auth.refresh_reuse_detected'",
    )
    assert audited == [(1,)]


async def test_concurrent_refreshes_with_one_token_never_yield_two_live_pairs(
    api: AuthApi, db_urls: DbUrls
) -> None:
    alice = await api.sign_up(ALICE, "alice")

    responses = await asyncio.gather(*(api.refresh(alice.refresh_token) for _ in range(5)))

    # One rotation wins; every duplicate is reuse, which revokes the session (strict D-042).
    assert sorted(r.status_code for r in responses) == [200, 401, 401, 401, 401]
    assert await execute(db_urls.migrator, "SELECT revoke_reason FROM core.user_sessions") == [
        ("REFRESH_REUSE",)
    ]


async def test_a_session_does_not_expire_with_time_or_inactivity(
    api: AuthApi, db_urls: DbUrls
) -> None:
    """D-099 (persistent sign-in): no time- or inactivity-based expiry; every refresh still
    rotates, and a rotated token presented again still revokes the session."""
    alice = await api.sign_up(ALICE, "alice")
    start = api.services.clock()

    # A year and a half without opening the app: the stored token still renews silently.
    api.services.clock = lambda: start + timedelta(days=550)
    renewed = await api.refresh(alice.refresh_token)
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["data"]["refresh_token_expires_in"] is None
    assert await execute(
        db_urls.migrator, "SELECT count(*) FROM core.refresh_tokens WHERE expires_at IS NOT NULL"
    ) == [(0,)]

    # Reuse detection is unchanged: the old token comes back, the whole session ends.
    reused = await api.refresh(alice.refresh_token)
    assert reused.status_code == 401
    assert reused.json()["error"]["code"] == "SESSION_REVOKED"
    after = await api.refresh(renewed.json()["data"]["refresh_token"])
    assert after.json()["error"]["code"] == "SESSION_REVOKED"


async def test_a_configured_lifetime_is_still_enforced_from_each_rotation(
    api: AuthApi,
) -> None:
    """A deployment may still set a lifetime (``refresh_token_ttl_days``); none is set by
    default."""
    api.services.refresh_ttl = timedelta(days=30)
    alice = await api.sign_up(ALICE, "alice")
    start = api.services.clock()

    api.services.clock = lambda: start + timedelta(days=20)
    rotated = (await api.refresh(alice.refresh_token)).json()["data"]["refresh_token"]
    api.services.clock = lambda: start + timedelta(days=45)
    rotated_again = await api.refresh(rotated)
    assert rotated_again.status_code == 200
    assert rotated_again.json()["data"]["refresh_token_expires_in"] == 30 * 24 * 3600

    api.services.clock = lambda: start + timedelta(days=75, seconds=1)
    expired = await api.refresh(rotated_again.json()["data"]["refresh_token"])
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "SESSION_REVOKED"


async def test_expired_refresh_does_not_touch_the_account(api: AuthApi, db_urls: DbUrls) -> None:
    api.services.refresh_ttl = timedelta(days=30)
    alice = await api.sign_up(ALICE, "alice")
    start = api.services.clock()
    api.services.clock = lambda: start + timedelta(days=31)

    assert (await api.refresh(alice.refresh_token)).status_code == 401

    # D-042: the lifetime affects the session only. The account and phone binding remain,
    # and signing in again reaches the same account.
    api.services.clock = lambda: datetime.now(UTC)
    again = await api.sign_in(ALICE)
    assert again["user"]["public_id"] == alice.public_id
    assert await execute(db_urls.migrator, "SELECT count(*) FROM core.users") == [(1,)]


async def test_unknown_refresh_token_is_unauthenticated(api: AuthApi) -> None:
    response = await api.refresh("rt_" + "x" * 43)
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


# -------------------------------------------------------------------- logout and sessions
async def test_logout_ends_the_session_server_side(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")

    out = await api.client.post("/v1/auth/logout", headers=bearer(alice.access_token))

    assert out.status_code == 200
    me = await api.client.get("/v1/me", headers=bearer(alice.access_token))
    assert me.status_code == 401
    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    assert (await api.refresh(alice.refresh_token)).json()["error"]["code"] == "SESSION_REVOKED"


async def test_a_new_sign_in_replaces_the_previous_session(api: AuthApi, db_urls: DbUrls) -> None:
    """Owner D-076 item 6: one active session per account; the new OTP sign-in revokes the old
    one (no device binding: any device may sign in after the other session ends)."""
    alice = await api.sign_up(ALICE, "alice")
    phone_b = await api.sign_in(ALICE, installation=uuid.uuid4())
    b_headers = bearer(phone_b["tokens"]["access_token"])

    old = await api.client.get("/v1/me", headers=bearer(alice.access_token))
    assert old.json()["error"]["code"] == "SESSION_REVOKED"
    assert (await api.refresh(alice.refresh_token)).json()["error"]["code"] == "SESSION_REVOKED"
    listed = await api.client.get("/v1/auth/sessions", headers=b_headers)
    sessions = listed.json()["data"]["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["current"] is True
    rows = await execute(
        db_urls.migrator,
        "SELECT revoke_reason FROM core.user_sessions ORDER BY created_at",
    )
    assert rows == [("REPLACED",), (None,)]
    events = await execute(db_urls.migrator, "SELECT event_type FROM core.session_security_events")
    assert events == [("SESSION_REPLACED",)]

    # After a logout the account signs in anywhere again.
    await api.client.post("/v1/auth/logout", headers=b_headers)
    phone_c = await api.sign_in(ALICE, installation=uuid.uuid4())
    me_c = await api.client.get("/v1/me", headers=bearer(phone_c["tokens"]["access_token"]))
    assert me_c.status_code == 200


async def test_a_user_cannot_see_or_revoke_another_users_session(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")
    bob = await api.sign_up(BOB, "bob")
    alice_sessions = await api.client.get("/v1/auth/sessions", headers=bearer(alice.access_token))
    alice_session = alice_sessions.json()["data"]["sessions"][0]["session_id"]

    bob_view = await api.client.get("/v1/auth/sessions", headers=bearer(bob.access_token))
    attempt = await api.client.delete(
        f"/v1/auth/sessions/{alice_session}", headers=bearer(bob.access_token)
    )
    malformed = await api.client.delete(
        "/v1/auth/sessions/not-a-session", headers=bearer(bob.access_token)
    )

    assert alice_session not in bob_view.text
    assert attempt.status_code == 404  # identical to a session that does not exist
    assert attempt.json()["error"]["code"] == "NOT_FOUND"
    assert malformed.status_code == 404
    assert (await api.client.get("/v1/me", headers=bearer(alice.access_token))).status_code == 200


# ------------------------------------------------------------------------------- step-up
async def _step_up(api: AuthApi, access_token: str, token: str) -> int:
    response = await api.client.post(
        "/v1/auth/step-up",
        json={"firebase_id_token": token},
        headers={**bearer(access_token), **INTEGRITY},
    )
    return response.status_code


async def test_step_up_needs_a_fresh_otp_for_the_same_phone(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")
    sensitive = await api.client.post("/v1/__test__/sensitive", headers=bearer(alice.access_token))
    assert sensitive.json()["error"]["code"] == "STEP_UP_REQUIRED"

    stale = emulator_token(ALICE, auth_time=datetime.now(UTC) - timedelta(minutes=10))
    assert await _step_up(api, alice.access_token, stale) == 403
    assert await _step_up(api, alice.access_token, emulator_token(BOB)) == 403
    assert await _step_up(api, alice.access_token, emulator_token(ALICE)) == 200

    allowed = await api.client.post("/v1/__test__/sensitive", headers=bearer(alice.access_token))
    assert allowed.status_code == 200

    later = api.services.clock()
    api.services.clock = lambda: later + timedelta(minutes=6)
    expired = await api.client.post("/v1/__test__/sensitive", headers=bearer(alice.access_token))
    assert expired.json()["error"]["code"] == "STEP_UP_REQUIRED"


# --------------------------------------------------------------- anonymous and forged access
def _protected_routes(app: FastAPI) -> Iterator[tuple[str, str]]:
    """Every documented ``/v1`` operation except the public sign-in endpoints."""
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/v1/") or path in PUBLIC_ROUTES:
            continue
        for method in operations:
            yield method.upper(), path.replace("{session_id}", "SES-0000000000AB")


async def test_every_protected_route_rejects_anonymous_and_forged_callers(
    app: FastAPI, api: AuthApi
) -> None:
    alice = await api.sign_up(ALICE, "alice")
    foreign = AccessTokenIssuer(
        load_signing_key(generate_signing_key_pem()), ttl=timedelta(minutes=10)
    ).issue(AccessClaims(alice.public_id, "SES-0000000000AB"), now=datetime.now(UTC))
    expired = api.services.access_tokens.issue(
        AccessClaims(alice.public_id, "SES-0000000000AB"),
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    routes = list(_protected_routes(app))
    assert len(routes) >= 7

    for method, path in routes:
        for headers in (
            {},
            {"Authorization": "Bearer not-a-jwt"},
            {"Authorization": f"Basic {alice.access_token}"},
            bearer(foreign),
            bearer(expired),
        ):
            response = await api.client.request(method, path, headers=headers, json={})
            assert response.status_code == 401, (method, path, headers.keys())
            assert response.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_a_token_for_another_users_session_is_rejected(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")
    bob = await api.sign_up(BOB, "bob")
    bob_session = (
        await api.client.get("/v1/auth/sessions", headers=bearer(bob.access_token))
    ).json()["data"]["sessions"][0]["session_id"]
    # Validly signed, but pairing Alice's user ID with Bob's session.
    mixed = api.services.access_tokens.issue(
        AccessClaims(alice.public_id, bob_session), now=datetime.now(UTC)
    )

    response = await api.client.get("/v1/me", headers=bearer(mixed))

    assert response.status_code == 401


# ------------------------------------------------------------------ idempotency principal
async def test_idempotency_uses_the_authenticated_principal(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")
    bob = await api.sign_up(BOB, "bob")
    key = {"Idempotency-Key": str(uuid.uuid4())}

    anonymous = await api.client.post("/v1/__test__/idempotent", headers=key, json={})
    first = await api.client.post(
        "/v1/__test__/idempotent", headers={**key, **bearer(alice.access_token)}, json={}
    )
    replay = await api.client.post(
        "/v1/__test__/idempotent", headers={**key, **bearer(alice.access_token)}, json={}
    )
    other_user = await api.client.post(
        "/v1/__test__/idempotent", headers={**key, **bearer(bob.access_token)}, json={}
    )

    assert anonymous.status_code == 401
    assert first.status_code == 201
    assert replay.content == first.content
    assert replay.headers["Idempotent-Replayed"] == "true"
    assert other_user.status_code == 201
    assert other_user.content != first.content  # keys are scoped per authenticated user


# ------------------------------------------------------------------------------------ logs
@pytest.fixture
def captured_logs() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield stream
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


async def test_phone_numbers_and_secrets_never_reach_the_logs(
    api: AuthApi, captured_logs: io.StringIO
) -> None:
    nonce = await api.start("+91 98765 43210")
    alice = await api.sign_up(ALICE, "alice")
    rotated = (await api.refresh(alice.refresh_token)).json()["data"]
    await api.refresh(alice.refresh_token)  # reuse: logged as a security event

    output = captured_logs.getvalue()
    assert '"log_stream": "security"' in output
    assert "auth.refresh_reuse_detected" in output
    for secret in (
        "9876543210",
        "98765 43210",
        nonce,
        alice.access_token,
        alice.refresh_token,
        rotated["refresh_token"],
        rotated["access_token"],
    ):
        assert secret not in output


# ------------------------------------------------------------------------ database grants
async def test_deleted_accounts_cannot_use_their_sessions(api: AuthApi, db_urls: DbUrls) -> None:
    alice = await api.sign_up(ALICE, "alice")
    await set_user_status(db_urls.migrator, "DELETED")

    me = await api.client.get("/v1/me", headers=bearer(alice.access_token))
    refresh = await api.refresh(alice.refresh_token)

    assert me.json()["error"]["code"] == "SESSION_REVOKED"
    assert refresh.json()["error"]["code"] == "SESSION_REVOKED"


async def test_timestamps_are_timezone_aware(api: AuthApi, db_urls: DbUrls) -> None:
    await api.sign_up(ALICE, "alice")
    async with database(db_urls.migrator) as db, db.transaction() as session:
        issued: datetime = (
            await session.execute(text("SELECT issued_at FROM core.refresh_tokens"))
        ).scalar_one()
    assert issued.tzinfo is not None
