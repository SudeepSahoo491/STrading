"""P10 Super Admin recovery on real PostgreSQL (owner D-082 items 3, 5 and 6): phone OTP and both
trusted Gmail accounts, the new value proven, a 24-hour wait with alerts on every channel,
cancellation by the signed-in holder, and every session revoked at completion."""

from __future__ import annotations

from typing import Any

import pytest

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
