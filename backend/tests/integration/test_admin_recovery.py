"""P10 Super Admin recovery on real PostgreSQL (owner D-082 items 3, 5 and 6): phone OTP and both
trusted Gmail accounts, the new value proven, a 24-hour wait with alerts on every channel,
cancellation by the signed-in holder, and every session revoked at completion."""

from __future__ import annotations

from typing import Any

import pytest

from strading.staff.crypto import TOTP_STEP_SECONDS
from tests.integration.admin_helpers import (
    PASSWORD,
    PRIMARY,
    SECONDARY,
    SUPER_PHONE,
    AdminClient,
    AdminEnv,
    Credentials,
    admin_env,
    bootstrap,
    code_for,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
NEW_PASSWORD = "Recovered-Pass-Phrase-42"
DAY = 24 * 3600


async def _prove(client: AdminClient, operation: str) -> str:
    start = await client.ok("post", "/v1/admin/recovery", {"operation": operation}, status=201)
    flow = start["flow_token"]
    assert start["next_step"] == "PHONE"
    assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
    assert (await client.google(flow, PRIMARY)).status_code == 200
    assert (await client.google(flow, SECONDARY)).status_code == 200
    return str(flow)


async def _request(client: AdminClient, flow: str, **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = await client.ok(
        "post", "/v1/admin/recovery/request", {"flow_token": flow, **extra}, status=201
    )
    return data


async def _complete(client: AdminClient, requested: dict[str, Any]) -> Any:
    return await client.post(
        f"/v1/admin/recovery/{requested['recovery_id']}/complete",
        {"completion_token": requested["completion_token"]},
    )


async def _setup(env: AdminEnv, client: AdminClient) -> Credentials:
    creds = await bootstrap(env, client)
    await client.login(creds)
    return creds


async def test_password_recovery_waits_24_hours_alerts_and_revokes_sessions(
    db_urls: DbUrls,
) -> None:
    async with admin_env(db_urls) as env, env.client() as holder, env.client() as stranger:
        creds = await _setup(env, holder)
        flow = await _prove(stranger, "RESET_PASSWORD")
        weak = await stranger.post(
            "/v1/admin/recovery/request", {"flow_token": flow, "new_password": "short"}
        )
        assert weak.status_code == 422
        requested = await _request(stranger, flow, new_password=NEW_PASSWORD)
        too_early = await _complete(stranger, requested)
        assert too_early.status_code == 409
        # The holder sees the pending recovery at once.
        session = await holder.ok("get", "/v1/admin/auth/session")
        assert [r["recovery_id"] for r in session["pending_recoveries"]] == [
            requested["recovery_id"]
        ]
        env.clock.advance(DAY - 120)
        assert (await _complete(stranger, requested)).status_code == 409
        env.clock.advance(180)
        wrong_token = await stranger.post(
            f"/v1/admin/recovery/{requested['recovery_id']}/complete",
            {"completion_token": "x" * 43},
        )
        assert wrong_token.status_code == 401
        done = await _complete(stranger, requested)
        assert done.status_code == 200, done.text
        assert done.json()["data"]["sessions_revoked"] == 1
        assert done.json()["data"]["username"] is None
        # Every session ended; only the new password works now.
        assert (await holder.get("/v1/admin/auth/session")).status_code == 401
        old = await holder.post(
            "/v1/admin/auth/login", {"username": creds.username, "password": PASSWORD}
        )
        assert old.status_code == 401
        creds.password = NEW_PASSWORD
        await holder.login(creds)
        # A completion token works once.
        assert (await _complete(stranger, requested)).status_code == 401
    rows = await execute(
        db_urls.migrator,
        "SELECT alert_type, channel FROM core.admin_security_alerts "
        "WHERE alert_type LIKE 'RECOVERY%' ORDER BY alert_type, channel",
    )
    channels = ["ADMIN_PANEL", "PHONE", "PRIMARY_GMAIL", "SECONDARY_GMAIL"]
    assert rows == [("RECOVERY_COMPLETED", c) for c in channels] + [
        ("RECOVERY_REQUESTED", c) for c in channels
    ]


async def test_recovery_always_needs_both_gmail_accounts(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _setup(env, client)
        start = await client.ok(
            "post", "/v1/admin/recovery", {"operation": "RESET_PASSWORD"}, status=201
        )
        flow = start["flow_token"]
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
        assert (await client.google(flow, PRIMARY)).status_code == 200
        # The primary again, or any other account, is not the secondary (D-082 item 6).
        assert (await client.google(flow, PRIMARY)).status_code == 401
        assert (await client.google(flow, ("other@gmail.com", "g-other"))).status_code == 401
        early = await client.post(
            "/v1/admin/recovery/request", {"flow_token": flow, "new_password": NEW_PASSWORD}
        )
        assert early.status_code == 409
        # An unknown phone never identifies a profile.
        other = await client.ok(
            "post", "/v1/admin/recovery", {"operation": "RECOVER_USERNAME"}, status=201
        )
        assert (await client.phone(other["flow_token"], "+919812344444")).status_code == 401


async def test_forgotten_username_is_returned_after_the_wait(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await _setup(env, client)
        requested = await _request(client, await _prove(client, "RECOVER_USERNAME"))
        env.clock.advance(DAY + 1)
        done = await _complete(client, requested)
        assert done.json()["data"]["username"] == creds.username


async def test_phone_change_proves_the_new_phone(db_urls: DbUrls) -> None:
    new_phone = "+919812366666"
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await _setup(env, client)
        flow = await _prove(client, "CHANGE_PHONE")
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 401  # must be new
        assert (await client.phone(flow, new_phone)).status_code == 200
        requested = await _request(client, flow)
        env.clock.advance(DAY + 1)
        assert (await _complete(client, requested)).status_code == 200
        creds.phone = new_phone
        await client.login(creds)
        creds.phone = SUPER_PHONE
        start = await client.ok(
            "post",
            "/v1/admin/auth/login",
            {"username": creds.username, "password": creds.password},
            status=201,
        )
        assert (await client.phone(start["flow_token"], SUPER_PHONE)).status_code == 401


async def test_primary_gmail_change(db_urls: DbUrls) -> None:
    new_primary = ("fresh.primary@gmail.com", "g-fresh-primary")
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await _setup(env, client)
        flow = await _prove(client, "CHANGE_PRIMARY_GMAIL")
        assert (await client.google(flow, SECONDARY)).status_code == 401  # already in use
        assert (await client.google(flow, new_primary)).status_code == 200
        requested = await _request(client, flow)
        env.clock.advance(DAY + 1)
        assert (await _complete(client, requested)).status_code == 200
        creds.primary = new_primary
        await client.login(creds)


async def test_lost_authenticator_is_replaced_after_the_wait(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await _setup(env, client)
        flow = await _prove(client, "RESET_AUTHENTICATOR")
        new_secret = await client.enrol(flow)
        wrong = await client.post(
            "/v1/admin/recovery/request", {"flow_token": flow, "totp_code": "000000"}
        )
        assert wrong.status_code == 401
        flow = await _prove(client, "RESET_AUTHENTICATOR")
        new_secret = await client.enrol(flow)
        requested = await _request(client, flow, totp_code=code_for(new_secret, env.clock))
        env.clock.advance(DAY + 1)
        assert (await _complete(client, requested)).status_code == 200
        creds.totp_secret = new_secret
        await client.login(creds)
    rows = await execute(
        db_urls.migrator, "SELECT status FROM core.admin_totp_factors ORDER BY created_at"
    )
    assert [row[0] for row in rows] == ["RETIRED", "ACTIVE"]


async def test_the_holder_can_cancel_and_only_one_request_is_pending(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as holder, env.client() as stranger:
        creds = await _setup(env, holder)
        requested = await _request(
            stranger, await _prove(stranger, "RESET_PASSWORD"), new_password=NEW_PASSWORD
        )
        second = await stranger.post(
            "/v1/admin/recovery/request",
            {"flow_token": await _prove(stranger, "RECOVER_USERNAME")},
        )
        assert second.status_code == 409
        need_step_up = await holder.post(
            f"/v1/admin/recovery/{requested['recovery_id']}/cancel", {"reason": "Not me"}
        )
        assert need_step_up.json()["error"]["code"] == "STAFF_STEP_UP_REQUIRED"
        await holder.step_up(creds)
        cancelled = await holder.ok(
            "post", f"/v1/admin/recovery/{requested['recovery_id']}/cancel", {"reason": "Not me"}
        )
        assert cancelled["status"] == "CANCELLED"
        env.clock.advance(DAY + 1)
        assert (await _complete(stranger, requested)).status_code == 401
        # The old password still works; nothing changed.
        await holder.login(creds)


async def test_completion_window_closes(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _setup(env, client)
        requested = await _request(
            client, await _prove(client, "RESET_PASSWORD"), new_password=NEW_PASSWORD
        )
        env.clock.advance(DAY + 72 * 3600 + 1)
        assert (await _complete(client, requested)).status_code == 401


async def test_the_database_refuses_a_shorter_wait(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _setup(env, client)
    with pytest.raises(Exception):  # noqa: B017, PT011 - the cooling-off CHECK
        await execute(
            db_urls.migrator,
            "INSERT INTO core.admin_recovery_requests (id, public_id, admin_user_id, operation, "
            "status, requested_at, effective_at, complete_before, completion_token_hash) "
            "SELECT gen_random_uuid(), 'ARC-AAAAAAAAAAAA', id, 'RECOVER_USERNAME', 'PENDING', "
            "now(), now() + interval '23 hours', now() + interval '48 hours', "
            "sha256('t'::bytea) FROM core.admin_users",
        )


# ---- D-120: forgot password or username by phone or by Gmail, each with the authenticator ------
async def _start(client: AdminClient, operation: str, method: str) -> dict[str, Any]:
    data: dict[str, Any] = await client.ok(
        "post", "/v1/admin/recovery", {"operation": operation, "method": method}, status=201
    )
    return data


async def _authenticator(
    env: AdminEnv, client: AdminClient, flow: str, creds: Credentials, *, code: str | None = None
) -> Any:
    env.clock.advance(TOTP_STEP_SECONDS)  # never the step the sign-in already used
    return await client.post(
        "/v1/admin/auth/flow/authenticator-code",
        {"flow_token": flow, "totp_code": code or code_for(creds.totp_secret, env.clock)},
    )


@pytest.mark.parametrize("method", ["PHONE", "GMAIL"])
async def test_forgot_password_by_one_way_and_the_authenticator(
    db_urls: DbUrls, method: str
) -> None:
    async with admin_env(db_urls) as env, env.client() as holder, env.client() as stranger:
        creds = await _setup(env, holder)
        start = await _start(stranger, "RESET_PASSWORD", method)
        flow = start["flow_token"]
        assert start["next_step"] == ("PHONE" if method == "PHONE" else "GOOGLE_ANY")
        first = (
            await stranger.phone(flow, SUPER_PHONE)
            if method == "PHONE"
            else await stranger.google(flow, SECONDARY)  # either trusted Gmail
        )
        assert first.status_code == 200, first.text
        assert first.json()["data"]["next_step"] == "AUTHENTICATOR"
        # Nothing can be requested before the authenticator code.
        early = await stranger.post(
            "/v1/admin/recovery/request", {"flow_token": flow, "new_password": NEW_PASSWORD}
        )
        assert early.status_code == 409
        step = await _authenticator(env, stranger, flow, creds)
        assert step.status_code == 200, step.text
        assert step.json()["data"]["next_step"] is None
        requested = await _request(stranger, flow, new_password=NEW_PASSWORD)
        # The 24-hour wait is unchanged (owner, D-120).
        assert (await _complete(stranger, requested)).status_code == 409
        env.clock.advance(DAY + 60)
        assert (await _complete(stranger, requested)).status_code == 200
        creds.password = NEW_PASSWORD
        await holder.login(creds)
    audit = await execute(
        db_urls.migrator,
        "SELECT after_snapshot->>'method' FROM audit.audit_logs "
        "WHERE action = 'admin.recovery_started' ORDER BY chain_position DESC LIMIT 1",
    )
    assert audit == [(method,)]


async def test_a_wrong_or_reused_authenticator_code_is_refused(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        creds = await _setup(env, client)
        flow = (await _start(client, "RECOVER_USERNAME", "PHONE"))["flow_token"]
        assert (await client.phone(flow, SUPER_PHONE)).status_code == 200
        wrong = await _authenticator(env, client, flow, creds, code="000000")
        assert wrong.status_code == 401
        good = code_for(creds.totp_secret, env.clock)
        accepted = await client.post(
            "/v1/admin/auth/flow/authenticator-code", {"flow_token": flow, "totp_code": good}
        )
        assert accepted.status_code == 200, accepted.text
        username = await _request(client, flow)
        env.clock.advance(DAY + 60)
        done = await _complete(client, username)
        assert done.json()["data"]["username"] == creds.username
        # The same code cannot prove a second flow.
        again = (await _start(client, "RECOVER_USERNAME", "PHONE"))["flow_token"]
        assert (await client.phone(again, SUPER_PHONE)).status_code == 200
        reused = await client.post(
            "/v1/admin/auth/flow/authenticator-code", {"flow_token": again, "totp_code": good}
        )
        assert reused.status_code == 401


async def test_an_unknown_gmail_identifies_nobody(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _setup(env, client)
        flow = (await _start(client, "RESET_PASSWORD", "GMAIL"))["flow_token"]
        stranger_gmail = ("someone.else@gmail.com", "g-someone-else")
        assert (await client.google(flow, stranger_gmail)).status_code == 401


@pytest.mark.parametrize(
    "operation", ["RESET_AUTHENTICATOR", "CHANGE_PHONE", "CHANGE_PRIMARY_GMAIL"]
)
async def test_other_operations_still_need_the_phone_and_both_gmails(
    db_urls: DbUrls, operation: str
) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _setup(env, client)
        refused = await client.post(
            "/v1/admin/recovery", {"operation": operation, "method": "PHONE"}
        )
        assert refused.status_code == 422
        start = await client.ok("post", "/v1/admin/recovery", {"operation": operation}, status=201)
        assert start["next_step"] == "PHONE"
