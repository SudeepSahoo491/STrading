"""P10 staff authentication on real PostgreSQL: the one-time Super Admin bootstrap, sign-in with
every D-082 factor in order, step-up, the web session limits, logout, password change and
session revocation (owner D-011 as approved by D-082, D-083 item 3; engineering D-087)."""

from __future__ import annotations

import pytest

from strading.staff.crypto import TOTP_STEP_SECONDS
from tests.integration.admin_helpers import (
    ACTION_PASSWORD,
    PASSWORD,
    PRIMARY,
    SECONDARY,
    SUPER_PHONE,
    AdminClient,
    admin_env,
    bootstrap,
    code_for,
    google_token,
    super_admin,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.order_helpers import p6_env

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _code(response: object) -> str:
    return str(response.json()["error"]["code"])  # type: ignore[attr-defined]


async def _audit_actions(db_urls: DbUrls) -> list[str]:
    rows = await execute(
        db_urls.migrator, "SELECT action FROM audit.audit_logs ORDER BY created_at"
    )
    return [row[0] for row in rows]


# ---- bootstrap (D-082 item 7) ------------------------------------------------------------------
async def test_bootstrap_runs_once_and_the_token_cannot_be_replayed(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        token = await env.bootstrap_token()
        first = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
        assert first.status_code == 201
        # The token is spent the moment a bootstrap starts: a replay fails at once.
        replay = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
        assert replay.status_code == 401
        assert _code(replay) == "ADMIN_FLOW_INVALID"
        creds = await bootstrap(env, client)
        assert creds.staff_id.startswith("STF-")
        # Afterwards bootstrap is disabled for good, even with a token issued before.
        with pytest.raises(RuntimeError):
            await env.bootstrap_token()
        late = await client.post("/v1/admin/bootstrap", {"bootstrap_token": "x" * 43})
        assert late.status_code == 404
    rows = await execute(
        db_urls.migrator,
        "SELECT role, status, secondary_email IS NOT NULL FROM core.admin_users",
    )
    assert rows == [("SUPER_ADMIN", "ACTIVE", True)]
    assert "admin.bootstrap_completed" in await _audit_actions(db_urls)


async def test_the_database_allows_exactly_one_super_admin(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await bootstrap(env, client)
    # Even the table owner cannot add a second one or suspend the only one.
    for statement in (
        "INSERT INTO core.admin_users (id, public_id, username, role, status, password_hash, "
        "phone_encrypted, phone_key_version, phone_lookup_hash, phone_hmac_key_version, "
        "phone_last4, primary_google_subject, primary_email, secondary_google_subject, "
        "secondary_email) SELECT gen_random_uuid(), 'STF-AAAAAAAAAAAA', 'second_one', "
        "'SUPER_ADMIN', 'ACTIVE', password_hash, phone_encrypted, 1, "
        "sha256('x'::bytea), 1, '0000', 'g2', 'a@gmail.com', 'g3', 'b@gmail.com' "
        "FROM core.admin_users",
        "UPDATE core.admin_users SET status = 'SUSPENDED'",
        "DELETE FROM core.admin_users",
    ):
        with pytest.raises(Exception):  # noqa: B017, PT011 - any database refusal
            await execute(db_urls.migrator, statement)


async def test_bootstrap_refuses_a_wrong_factor_and_one_gmail_twice(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        start = await client.ok(
            "post",
            "/v1/admin/bootstrap",
            {"bootstrap_token": await env.bootstrap_token()},
            status=201,
        )
        flow = start["flow_token"]
        # Steps run in order: Google before the phone is not expected.
        early = await client.google(flow, PRIMARY)
        assert early.status_code == 409
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
        assert (await client.google(flow, PRIMARY)).status_code == 200
        # D-082 item 6: the secondary must be a different Google account.
        same = await client.google(flow, PRIMARY)
        assert same.status_code == 401
        assert _code(same) == "ADMIN_SIGN_IN_FAILED"
        # A Google account without a verified Gmail address is refused.
        unverified = await client.step(
            flow, "google", google_token("x@gmail.com", "g-x", now=env.clock.now, verified=False)
        )
        assert unverified.status_code == 401
        workspace = await client.step(
            flow, "google", google_token("boss@company.com", "g-w", now=env.clock.now)
        )
        assert workspace.status_code == 401
        # Completing early is refused: every factor first.
        early_complete = await client.post(
            "/v1/admin/bootstrap/complete",
            {
                "flow_token": flow,
                "username": "owner_admin",
                "password": PASSWORD,
                "totp_code": "123456",
            },
        )
        assert early_complete.status_code == 409
        # The fifth failure ends the flow (a step out of order is not a failed factor).
        await client.step(flow, "google", google_token("y@yahoo.com", "g-y", now=env.clock.now))
        fifth = await client.google(flow, PRIMARY)
        assert _code(fifth) == "ADMIN_SIGN_IN_FAILED"
        dead = await client.google(flow, SECONDARY)
        assert dead.status_code == 401
        assert _code(dead) == "ADMIN_FLOW_INVALID"
    assert "admin.verification_failed" in await _audit_actions(db_urls)


async def test_a_firebase_token_from_before_the_flow_is_refused(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        old_token = google_token(*PRIMARY, now=env.clock.now)
        env.clock.advance(300)
        start = await client.ok(
            "post",
            "/v1/admin/bootstrap",
            {"bootstrap_token": await env.bootstrap_token()},
            status=201,
        )
        flow = start["flow_token"]
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
        stale = await client.step(flow, "google", old_token)
        assert stale.status_code == 401


# ---- sign-in (D-082 item 2) --------------------------------------------------------------------
async def test_sign_in_needs_every_factor_in_order(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        start = await client.ok(
            "post",
            "/v1/admin/auth/login",
            {"username": creds.username, "password": creds.password},
            status=201,
        )
        flow = start["flow_token"]
        assert start["completed_steps"] == ["PASSWORD"]
        # The authenticator alone is not enough: phone and primary Gmail come first.
        early = await client.post(
            "/v1/admin/auth/login/complete",
            {"flow_token": flow, "totp_code": code_for(creds.totp_secret, env.clock)},
        )
        assert early.status_code == 409
        assert (await client.phone(flow, "+919812399999")).status_code == 401  # wrong phone
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
        # The secondary Gmail is not the sign-in Gmail (D-082 item 2).
        assert (await client.google(flow, SECONDARY)).status_code == 401
        step = await client.google(flow, PRIMARY)
        assert step.json()["data"]["next_step"] is None
        wrong_code = await client.post(
            "/v1/admin/auth/login/complete", {"flow_token": flow, "totp_code": "000000"}
        )
        assert wrong_code.status_code == 401
        done = await client.post(
            "/v1/admin/auth/login/complete",
            {"flow_token": flow, "totp_code": code_for(creds.totp_secret, env.clock)},
        )
        assert done.status_code == 200, done.text
        cookie = done.headers["set-cookie"]
        assert cookie.startswith("__Host-strading-admin=")
        for flag in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
            assert flag.lower() in cookie.lower()
        data = done.json()["data"]
        assert data["staff"]["role"] == "SUPER_ADMIN"
        assert "private_overrides.manage" in data["capabilities"]
        # The flow is spent.
        again = await client.post(
            "/v1/admin/auth/login/complete",
            {"flow_token": flow, "totp_code": code_for(creds.totp_secret, env.clock)},
        )
        assert _code(again) == "ADMIN_FLOW_INVALID"
    actions = await _audit_actions(db_urls)
    assert "admin.login" in actions
    assert "admin.login_failed" in actions


async def test_wrong_password_and_unknown_user_look_the_same_and_are_audited(
    db_urls: DbUrls,
) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        wrong = await client.post(
            "/v1/admin/auth/login", {"username": creds.username, "password": "nope-nope-nope"}
        )
        unknown = await client.post(
            "/v1/admin/auth/login", {"username": "nobody_here", "password": "nope-nope-nope"}
        )
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json()["error"] == unknown.json()["error"]
    rows = await execute(
        db_urls.migrator,
        "SELECT resource_id FROM audit.audit_logs WHERE action = 'admin.login_failed' "
        "ORDER BY created_at",
    )
    assert [row[0] for row in rows] == [creds.staff_id, "unknown"]


async def test_an_authenticator_code_is_never_accepted_twice(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await client.login(creds)
        await client.set_action_password(creds)
        code = code_for(creds.totp_secret, env.clock)
        first = await client.post(
            "/v1/admin/auth/step-up", {"action_password": ACTION_PASSWORD, "totp_code": code}
        )
        assert first.status_code == 200
        replay = await client.post(
            "/v1/admin/auth/step-up", {"action_password": ACTION_PASSWORD, "totp_code": code}
        )
        assert replay.status_code == 401


# ---- the admin session (D-083 item 3) -----------------------------------------------------------
async def test_a_consumer_token_never_reaches_the_admin_api(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as consumer, admin_env(db_urls) as env, env.client() as client:
        account = await consumer.member("consumer1")
        creds = await bootstrap(env, client)
        bearer = {"Authorization": f"Bearer {account.access_token}"}
        for path in ("/v1/admin/auth/session", "/v1/admin/users", "/v1/admin/dashboard"):
            response = await client.http.get(path, headers=bearer)
            assert response.status_code == 401, path
        # A consumer token in the cookie is just an unknown session.
        client.http.cookies.set("__Host-strading-admin", account.access_token, domain="admin.test")
        assert (await client.http.get("/v1/admin/auth/session")).status_code == 401
        client.http.cookies.clear()
        # Even a valid admin session is refused when a bearer token rides along.
        await client.login(creds)
        assert (await client.get("/v1/admin/auth/session")).status_code == 200
        mixed = await client.get("/v1/admin/auth/session", headers=bearer)
        assert mixed.status_code == 401
        # And the consumer API serves no admin route at all.
        consumer_admin = await consumer.api.client.get("/v1/admin/users")
        assert consumer_admin.status_code == 404


async def test_csrf_and_cross_site_requests_are_refused(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (_env, client, creds):
        token = client.csrf
        client.csrf = None
        missing = await client.post("/v1/admin/auth/logout")
        assert missing.status_code == 403
        assert _code(missing) == "CSRF_FAILED"
        forged = await client.post(
            "/v1/admin/auth/logout", headers={"X-CSRF-Token": "forged-token-value"}
        )
        assert _code(forged) == "CSRF_FAILED"
        client.csrf = token
        cross = await client.post(
            "/v1/admin/auth/logout", headers={"Origin": "https://evil.example"}
        )
        assert cross.status_code == 403
        assert _code(cross) == "CSRF_FAILED"
        site = await client.post("/v1/admin/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})
        assert site.status_code == 403
        same_origin = await client.post(
            "/v1/admin/auth/logout", headers={"Origin": "https://admin.test"}
        )
        assert same_origin.status_code == 200
        # The session ended: the cookie no longer works.
        assert (await client.get("/v1/admin/auth/session")).status_code == 401
        assert creds.username


async def test_web_sessions_end_after_15_idle_minutes_and_8_hours(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await client.login(creds)
        env.clock.advance(14 * 60)
        assert (await client.get("/v1/admin/auth/session")).status_code == 200
        env.clock.advance(15 * 60 + 1)
        idle = await client.get("/v1/admin/auth/session")
        assert idle.status_code == 401
        assert _code(idle) == "SESSION_REVOKED"
        # Active all the time, the session still ends after 8 hours.
        await client.login(creds)
        for _ in range(40):
            env.clock.advance(14 * 60)
            response = await client.get("/v1/admin/auth/session")
            if response.status_code != 200:
                break
        assert response.status_code == 401
        assert _code(response) == "SESSION_REVOKED"
    rows = await execute(
        db_urls.migrator,
        "SELECT revoke_reason, absolute_expires_at - created_at <= interval '8 hours' "
        "FROM core.admin_sessions ORDER BY created_at",
    )
    assert rows == [("IDLE_TIMEOUT", True), ("ABSOLUTE_TIMEOUT", True)]


async def test_the_database_caps_the_web_session_at_8_hours(db_urls: DbUrls) -> None:
    async with super_admin(db_urls):
        pass
    with pytest.raises(Exception):  # noqa: B017, PT011 - the CHECK refuses it
        await execute(
            db_urls.migrator,
            "INSERT INTO core.admin_sessions (id, public_id, admin_user_id, client_type, "
            "token_hash, csrf_hash, last_seen_at, absolute_expires_at) SELECT gen_random_uuid(), "
            "'ASN-AAAAAAAAAAAA', id, 'WEB', sha256('a'::bytea), sha256('b'::bytea), now(), "
            "now() + interval '9 hours' FROM core.admin_users",
        )


async def test_step_up_is_required_and_expires(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await client.login(creds)
        need = await client.post(
            "/v1/admin/auth/password", {"new_password": "Another-Strong-Pass-99"}
        )
        assert need.status_code == 403
        assert _code(need) == "STAFF_STEP_UP_REQUIRED"
        # D-121: no action password yet, then the wrong one, then the sign-in password.
        missing = await client.post(
            "/v1/admin/auth/step-up",
            {
                "action_password": ACTION_PASSWORD,
                "totp_code": code_for(creds.totp_secret, env.clock),
            },
        )
        assert missing.status_code == 409
        assert _code(missing) == "ACTION_PASSWORD_REQUIRED"
        same = await client.post(
            "/v1/admin/auth/action-password",
            {
                "password": creds.password,
                "totp_code": code_for(creds.totp_secret, env.clock),
                "action_password": creds.password,
            },
        )
        assert same.status_code == 422
        await client.set_action_password(creds)
        bad = await client.post(
            "/v1/admin/auth/step-up",
            {
                "action_password": "wrong-password-x",
                "totp_code": code_for(creds.totp_secret, env.clock),
            },
        )
        assert bad.status_code == 401
        env.clock.advance(31)
        sign_in = await client.post(
            "/v1/admin/auth/step-up",
            {
                "action_password": creds.password,
                "totp_code": code_for(creds.totp_secret, env.clock),
            },
        )
        assert sign_in.status_code == 401
        env.clock.advance(31)
        await client.step_up(creds)
        env.clock.advance(5 * 60 + 1)
        assert (await client.get("/v1/admin/auth/session")).status_code == 200
        stale = await client.post(
            "/v1/admin/auth/password", {"new_password": "Another-Strong-Pass-99"}
        )
        assert _code(stale) == "STAFF_STEP_UP_REQUIRED"
    actions = await _audit_actions(db_urls)
    assert "admin.step_up" in actions
    assert "admin.step_up_failed" in actions


async def test_password_change_revokes_every_other_session(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as first, env.client() as second:
        creds = await bootstrap(env, first)
        await first.login(creds)
        await second.login(creds)
        await first.step_up(creds)
        weak = await first.post("/v1/admin/auth/password", {"new_password": "short"})
        assert weak.status_code == 422
        data = await first.ok(
            "post", "/v1/admin/auth/password", {"new_password": "Another-Strong-Pass-99"}
        )
        assert data["sessions_revoked"] == 1
        assert (await first.get("/v1/admin/auth/session")).status_code == 200
        assert (await second.get("/v1/admin/auth/session")).status_code == 401
        creds.password = "Another-Strong-Pass-99"
        await second.login(creds)
        old = await first.post(
            "/v1/admin/auth/login", {"username": creds.username, "password": PASSWORD}
        )
        assert old.status_code == 401
    rows = await execute(
        db_urls.migrator,
        "SELECT DISTINCT channel FROM core.admin_security_alerts "
        "WHERE alert_type = 'PASSWORD_CHANGED' ORDER BY 1",
    )
    assert [row[0] for row in rows] == ["ADMIN_PANEL", "PHONE", "PRIMARY_GMAIL", "SECONDARY_GMAIL"]


async def test_revoke_all_ends_every_session_including_this_one(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as first, env.client() as second:
        creds = await bootstrap(env, first)
        await first.login(creds)
        await second.login(creds)
        await first.step_up(creds)
        data = await first.ok("post", "/v1/admin/auth/sessions/revoke-all")
        assert data["sessions_revoked"] == 2
        assert (await first.get("/v1/admin/auth/session")).status_code == 401
        assert (await second.get("/v1/admin/auth/session")).status_code == 401


async def test_the_admin_api_sets_strict_security_headers(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        response = await client.get("/v1/admin/auth/config")
        assert response.status_code == 200
        csp = response.headers["content-security-policy"]
        for directive in (
            "default-src 'none'",
            "frame-ancestors 'none'",
            "object-src 'none'",
            "base-uri 'none'",
        ):
            assert directive in csp
        assert "unsafe-inline" not in csp
        assert "unsafe-eval" not in csp
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        assert "max-age" in response.headers["strict-transport-security"]
        # Errors carry the same headers.
        error = await client.get("/v1/admin/auth/session")
        assert error.status_code == 401
        assert error.headers["x-frame-options"] == "DENY"
        assert "Traceback" not in error.text


async def test_sign_in_attempts_are_rate_limited_per_account(db_urls: DbUrls) -> None:
    async with (
        admin_env(db_urls, admin_login_limit_per_account_per_hour=3) as env,
        env.client() as client,
    ):
        creds = await bootstrap(env, client)
        for _ in range(3):
            await client.post(
                "/v1/admin/auth/login", {"username": creds.username, "password": "wrong-pass-1"}
            )
        limited = await client.post(
            "/v1/admin/auth/login", {"username": creds.username, "password": creds.password}
        )
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1


async def test_flows_expire(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        start = await client.ok(
            "post",
            "/v1/admin/auth/login",
            {"username": creds.username, "password": creds.password},
            status=201,
        )
        env.clock.advance(11 * 60)
        late = await client.phone(start["flow_token"], creds.phone)
        assert _code(late) == "ADMIN_FLOW_INVALID"
        assert TOTP_STEP_SECONDS == 30


async def test_staff_tables_are_closed_to_other_roles(db_urls: DbUrls) -> None:
    async with super_admin(db_urls):
        pass
    for url in (db_urls.app, db_urls.admin, db_urls.readonly):
        for table in (
            "core.admin_users",
            "core.admin_sessions",
            "core.admin_totp_factors",
            "core.admin_auth_flows",
        ):
            with pytest.raises(Exception):  # noqa: B017, PT011 - permission denied
                await execute(url, f"SELECT count(*) FROM {table}")


def _unused(_: AdminClient) -> None:
    """Keeps the type import for readers of the helpers."""


def test_the_operator_tool_issues_one_token_and_stops_after_bootstrap(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio  # noqa: PLC0415 - local to this synchronous test

    from strading.tools.admin_bootstrap_token import main  # noqa: PLC0415

    monkeypatch.setenv("STRADING_ENV", "test")
    monkeypatch.setenv("STRADING_DATABASE_URL", db_urls.staff)
    assert main(["--hours", "1"]) == 0
    printed = capsys.readouterr().out
    token = printed.splitlines()[1].strip()
    assert len(token) >= 40

    async def use_it() -> None:
        async with admin_env(db_urls) as env, env.client() as client:
            started = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
            assert started.status_code == 201
            await bootstrap(env, client)

    asyncio.run(use_it())
    assert main(["--hours", "1"]) == 1  # the Super Admin exists: bootstrap is disabled
    hashes = asyncio.run(
        execute(db_urls.migrator, "SELECT count(*) FROM core.admin_bootstrap_tokens")
    )
    assert hashes == [(2,)]  # the tool's token and the helper's; only hashes are stored
