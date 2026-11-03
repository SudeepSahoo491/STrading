"""P11A: the Android Super Admin session on real PostgreSQL (owner D-082, D-083, D-105; D-106):
the device key, rotation, reuse detection, the 12-hour limit, revocation and separation."""

from __future__ import annotations

import asyncio
import base64
import secrets
from typing import Any

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from strading.staff import android
from tests.integration.admin_helpers import (
    ACTION_PASSWORD,
    AdminClient,
    AdminEnv,
    Credentials,
    bootstrap,
    code_for,
    super_admin,
)
from tests.integration.admin_helpers import admin_env as _admin_env
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.order_helpers import p6_env

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

HEADER = "X-Staff-Session"
HOUR = 3600
NEW_PASSWORD = "Another-Long-Pass-Phrase-9"


class Device:
    """The app's Keystore key, as the server sees it."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())

    @property
    def spki(self) -> bytes:
        return self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )

    def sign(self, message: bytes) -> str:
        return base64.b64encode(self.key.sign(message, ec.ECDSA(hashes.SHA256()))).decode()

    def registration(self, flow: str) -> dict[str, str]:
        return {
            "public_key": base64.b64encode(self.spki).decode(),
            "key_proof": self.sign(android.registration_message(flow, self.spki)),
            "key_security_level": "STRONGBOX",
        }


class Tokens:
    def __init__(self, data: dict[str, Any]) -> None:
        self.session_id: str = data["session_id"]
        self.generation: int = data["generation"]
        self.access: str = data["access_token"]
        self.refresh: str = data["refresh_token"]
        self.device_id: str = data["device_id"]
        self.absolute: str = data["absolute_expires_at"]

    @property
    def headers(self) -> dict[str, str]:
        return {HEADER: self.access}


def refresh_body(tokens: Tokens, device: Device, *, nonce: str | None = None) -> dict[str, Any]:
    nonce = nonce or secrets.token_urlsafe(24)
    message = android.refresh_message(tokens.session_id, tokens.generation, tokens.refresh, nonce)
    return {
        "session_id": tokens.session_id,
        "refresh_token": tokens.refresh,
        "nonce": nonce,
        "proof": device.sign(message),
    }


async def proven_flow(client: AdminClient, creds: Credentials) -> str:
    start = await client.ok(
        "post",
        "/v1/admin/auth/login",
        {"username": creds.username, "password": creds.password},
        status=201,
    )
    flow = str(start["flow_token"])
    assert (await client.phone(flow, creds.phone)).status_code == 200
    assert (await client.google(flow, creds.primary)).status_code == 200
    return flow


async def android_login(
    env: AdminEnv, client: AdminClient, creds: Credentials, device: Device
) -> Tokens:
    flow = await proven_flow(client, creds)
    env.clock.advance(31)  # a TOTP step is accepted once
    data = await client.ok(
        "post",
        "/v1/admin/auth/android/login/complete",
        {"flow_token": flow, "totp_code": code_for(creds.totp_secret, env.clock)}
        | device.registration(flow),
    )
    assert not client.http.cookies  # the app never receives the web session cookie
    return Tokens(data["tokens"])


async def anonymous_session(env: AdminEnv, tokens: Tokens) -> httpx2.Response:
    """Ask for the session with only the Android header (no cookie, no CSRF)."""
    async with env.client() as other:
        return await other.http.get("/v1/admin/auth/session", headers=tokens.headers)


def assert_ended(response: httpx2.Response) -> None:
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "SESSION_REVOKED"


async def session_row(db_urls: DbUrls, public_id: str) -> tuple[Any, ...]:
    rows = await execute(
        db_urls.migrator,
        "SELECT client_type, revoke_reason, device_id IS NOT NULL, "
        "absolute_expires_at - created_at FROM core.admin_sessions WHERE public_id = :p",
        {"p": public_id},
    )
    return tuple(rows[0])


async def actions(db_urls: DbUrls) -> list[str]:
    return [
        row[0] for row in await execute(db_urls.migrator, "SELECT action FROM audit.audit_logs")
    ]


async def test_android_sign_in_needs_every_factor_and_a_device_key(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        # Factors not finished: refused, however good the key is.
        start = await client.ok(
            "post",
            "/v1/admin/auth/login",
            {"username": creds.username, "password": creds.password},
            status=201,
        )
        early = await client.post(
            "/v1/admin/auth/android/login/complete",
            {"flow_token": start["flow_token"], "totp_code": "123456"}
            | device.registration(start["flow_token"]),
        )
        assert early.status_code == 409
        # A proof for another flow, another key's signature, a wrong authenticator code.
        flow = await proven_flow(client, creds)
        stolen = device.registration("another-flow-token-value")
        wrong_key = Device().sign(android.registration_message(flow, device.spki))
        env.clock.advance(31)
        good_code = code_for(creds.totp_secret, env.clock)
        for body in (
            stolen | {"flow_token": flow, "totp_code": good_code},
            device.registration(flow)
            | {"key_proof": wrong_key, "flow_token": flow, "totp_code": good_code},
            device.registration(flow) | {"flow_token": flow, "totp_code": "000000"},
        ):
            refused = await client.post("/v1/admin/auth/android/login/complete", body)
            assert refused.status_code == 401, refused.text
        tokens = await android_login(env, client, creds, device)
        kind, reason, has_device, lifetime = await session_row(db_urls, tokens.session_id)
    assert (kind, reason, has_device) == ("ANDROID", None, True)
    assert lifetime.total_seconds() == 12 * HOUR
    assert "admin.device_registered" in await actions(db_urls)


async def test_only_a_p256_key_can_be_registered(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        flow = await proven_flow(client, creds)
        other = ed25519.Ed25519PrivateKey.generate()
        spki = other.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        env.clock.advance(31)
        response = await client.post(
            "/v1/admin/auth/android/login/complete",
            {
                "flow_token": flow,
                "totp_code": code_for(creds.totp_secret, env.clock),
                "public_key": base64.b64encode(spki).decode(),
                "key_proof": base64.b64encode(
                    other.sign(android.registration_message(flow, spki))
                ).decode(),
                "key_security_level": "TEE",
            },
        )
        assert response.status_code == 401


async def test_the_android_session_works_like_the_web_without_cookie_or_csrf(
    db_urls: DbUrls,
) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as app:
            session = await app.http.get("/v1/admin/auth/session", headers=tokens.headers)
            assert session.status_code == 200
            data = session.json()["data"]
            assert data["csrf_token"] == ""
            assert data["idle_timeout_seconds"] == 0
            assert "users.read" in data["capabilities"]
            # A sensitive route needs the same server-side step-up as on the web.
            needs = await app.http.post(
                "/v1/admin/auth/password",
                json={"new_password": NEW_PASSWORD},
                headers=tokens.headers,
            )
            assert needs.status_code == 403
            assert needs.json()["error"]["code"] == "STAFF_STEP_UP_REQUIRED"
            # No idle timeout (a web rule, D-083 item 3): the access token is still valid.
            env.clock.advance(300)
            assert (await anonymous_session(env, tokens)).status_code == 200


async def test_a_new_token_used_by_several_requests_at_once_never_fails(db_urls: DbUrls) -> None:
    # Found on the phone (2026-11-02): the Dashboard sends its reads together right after a
    # sign-in or refresh; they raced to mark the token's first use and the guard answered 500.
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as app:
            answers = await asyncio.gather(
                *(app.http.get("/v1/admin/auth/session", headers=tokens.headers) for _ in range(8))
            )
        assert [answer.status_code for answer in answers] == [200] * 8


async def test_the_web_cookie_can_never_reach_an_android_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        cookie = {"Cookie": f"__Host-strading-admin={tokens.access}"}
        assert (await client.http.get("/v1/admin/auth/session", headers=cookie)).status_code == 401
        # Two credentials at once are refused, never merged.
        mixed = await client.http.get(
            "/v1/admin/auth/session", headers={**cookie, **tokens.headers}
        )
        assert mixed.status_code == 401


async def test_refresh_rotates_and_needs_the_device_key(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        # A stolen refresh token without the key: refused and audited, nothing rotated.
        stolen = await client.post("/v1/admin/auth/android/refresh", refresh_body(first, Device()))
        assert stolen.status_code == 401
        assert (await anonymous_session(env, first)).status_code == 200
        response = await client.post("/v1/admin/auth/android/refresh", refresh_body(first, device))
        assert response.status_code == 200, response.text
        second = Tokens(response.json()["data"])
        assert second.generation == 2
        assert second.access != first.access
        assert second.refresh != first.refresh
        assert second.absolute == first.absolute  # a refresh never extends the session
        assert (await anonymous_session(env, first)).status_code == 401  # the old access token
        assert (await anonymous_session(env, second)).status_code == 200
    assert "admin.device_proof_failed" in await actions(db_urls)


async def test_a_reused_refresh_token_revokes_the_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        second = Tokens(
            await client.ok("post", "/v1/admin/auth/android/refresh", refresh_body(first, device))
        )
        assert (await anonymous_session(env, second)).status_code == 200  # the new tokens are used
        reused = await client.post("/v1/admin/auth/android/refresh", refresh_body(first, device))
        assert_ended(reused)
        assert_ended(await anonymous_session(env, second))
        row = await session_row(db_urls, first.session_id)
    assert row[1] == "REFRESH_REUSE"
    assert "admin.refresh_reuse_detected" in await actions(db_urls)


async def test_a_lost_response_can_be_retried_only_with_a_new_signature(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        body = refresh_body(first, device)
        assert (await client.post("/v1/admin/auth/android/refresh", body)).status_code == 200
        # The response never arrived. The app signs again with a new nonce.
        retried = await client.post("/v1/admin/auth/android/refresh", refresh_body(first, device))
        assert retried.status_code == 200, retried.text
        third = Tokens(retried.json()["data"])
        assert third.generation == 3
        assert (await anonymous_session(env, third)).status_code == 200


async def test_a_captured_refresh_request_cannot_be_replayed(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        body = refresh_body(first, device)
        assert (await client.post("/v1/admin/auth/android/refresh", body)).status_code == 200
        replay = await client.post("/v1/admin/auth/android/refresh", body)
        assert_ended(replay)
    assert (await session_row(db_urls, first.session_id))[1] == "REFRESH_REUSE"


async def test_a_retry_after_the_grace_period_is_reuse(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        await client.ok("post", "/v1/admin/auth/android/refresh", refresh_body(first, device))
        env.clock.advance(61)
        late = await client.post("/v1/admin/auth/android/refresh", refresh_body(first, device))
        assert_ended(late)
    assert (await session_row(db_urls, first.session_id))[1] == "REFRESH_REUSE"


async def test_simultaneous_refreshes_never_fork_the_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        first = await android_login(env, client, creds, device)
        results = await asyncio.gather(
            *(
                client.post("/v1/admin/auth/android/refresh", refresh_body(first, device))
                for _ in range(6)
            )
        )
        codes = sorted(r.status_code for r in results)
        assert all(code in {200, 401} for code in codes), codes
        assert 200 in codes
        rows = await execute(
            db_urls.migrator,
            "SELECT count(*) FILTER (WHERE t.rotated_at IS NULL), count(*), "
            "count(DISTINCT t.generation) FROM core.admin_session_tokens t "
            "JOIN core.admin_sessions s ON s.id = t.session_id WHERE s.public_id = :p",
            {"p": first.session_id},
        )
    unrotated, total, generations = rows[0]
    assert unrotated <= 1  # at most one live generation, ever
    assert total == generations


async def test_the_12_hour_limit_is_enforced_however_often_it_refreshes(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        tokens = await android_login(env, client, creds, device)
        for _ in range(11):
            env.clock.advance(HOUR)
            tokens = Tokens(
                await client.ok(
                    "post", "/v1/admin/auth/android/refresh", refresh_body(tokens, device)
                )
            )
            assert (await anonymous_session(env, tokens)).status_code == 200
        env.clock.advance(HOUR + 1)
        ended = await client.post("/v1/admin/auth/android/refresh", refresh_body(tokens, device))
        assert_ended(ended)
        assert_ended(await anonymous_session(env, tokens))
    assert (await session_row(db_urls, tokens.session_id))[1] == "ABSOLUTE_TIMEOUT"


async def test_the_database_caps_the_android_session_at_12_hours(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await android_login(env, client, creds, Device())
    with pytest.raises(Exception, match="absolute_lifetime"):
        await execute(
            db_urls.migrator,
            "INSERT INTO core.admin_sessions (id, public_id, admin_user_id, client_type, "
            "token_hash, csrf_hash, created_at, last_seen_at, absolute_expires_at, device_id) "
            "SELECT gen_random_uuid(), 'ASN-AAAAAAAAAAAA', admin_user_id, 'ANDROID', "
            "sha256('x'), sha256('y'), now(), now(), now() + interval '13 hours', id "
            "FROM core.admin_devices LIMIT 1",
        )


async def test_logout_revokes_the_session_on_the_server(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        tokens = await android_login(env, client, creds, device)
        async with env.client() as app:
            out = await app.http.post("/v1/admin/auth/logout", headers=tokens.headers)
            assert out.status_code == 200
        assert_ended(await anonymous_session(env, tokens))
        late = await client.post("/v1/admin/auth/android/refresh", refresh_body(tokens, device))
        assert_ended(late)
    assert (await session_row(db_urls, tokens.session_id))[1] == "LOGOUT"


async def step_up_app(env: AdminEnv, app: AdminClient, tokens: Tokens, creds: Credentials) -> None:
    env.clock.advance(31)
    response = await app.http.post(
        "/v1/admin/auth/action-password",
        json={
            "password": creds.password,
            "totp_code": code_for(creds.totp_secret, env.clock),
            "action_password": ACTION_PASSWORD,
        },
        headers=tokens.headers,
    )
    assert response.status_code == 200, response.text
    env.clock.advance(31)
    response = await app.http.post(
        "/v1/admin/auth/step-up",
        json={
            "action_password": ACTION_PASSWORD,
            "totp_code": code_for(creds.totp_secret, env.clock),
        },
        headers=tokens.headers,
    )
    assert response.status_code == 200, response.text


async def test_a_password_change_from_the_app_ends_the_app_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as app:
            await step_up_app(env, app, tokens, creds)
            changed = await app.http.post(
                "/v1/admin/auth/password",
                json={"new_password": NEW_PASSWORD},
                headers=tokens.headers,
            )
            assert changed.status_code == 200, changed.text
        assert_ended(await anonymous_session(env, tokens))
    assert (await session_row(db_urls, tokens.session_id))[1] == "PASSWORD_CHANGED"


async def test_a_password_change_on_the_web_ends_the_app_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        env.clock.advance(31)
        await client.login(creds)
        env.clock.advance(31)
        await client.step_up(creds)
        await client.ok("post", "/v1/admin/auth/password", {"new_password": NEW_PASSWORD})
        assert_ended(await anonymous_session(env, tokens))


async def test_a_lost_phone_is_revoked_from_the_web(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        tokens = await android_login(env, client, creds, device)
        env.clock.advance(31)
        await client.login(creds)
        env.clock.advance(31)
        await client.step_up(creds)
        devices = await client.ok("get", "/v1/admin/auth/devices")
        assert [d["device_id"] for d in devices["items"]] == [tokens.device_id]
        await client.ok("post", f"/v1/admin/auth/devices/{tokens.device_id}/revoke", {})
        assert_ended(await anonymous_session(env, tokens))
        refused = await client.post("/v1/admin/auth/android/refresh", refresh_body(tokens, device))
        assert_ended(refused)
        # The revoked key can never be registered again; a new key on a new phone can.
        flow = await proven_flow(client, creds)
        env.clock.advance(31)
        again = await client.post(
            "/v1/admin/auth/android/login/complete",
            {"flow_token": flow, "totp_code": code_for(creds.totp_secret, env.clock)}
            | device.registration(flow),
        )
        assert again.status_code == 409
        assert again.json()["error"]["code"] == "ADMIN_DEVICE_REVOKED"
        async with env.client() as new_phone:
            replacement = await android_login(env, new_phone, creds, Device())
        assert replacement.device_id != tokens.device_id
    assert (await session_row(db_urls, tokens.session_id))[1] == "DEVICE_REVOKED"
    assert "admin.device_revoked" in await actions(db_urls)


async def test_another_accounts_device_is_never_found(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        await client.login(creds)
        env.clock.advance(31)
        await client.step_up(creds)
        missing = await client.post("/v1/admin/auth/devices/ADV-AAAAAAAAAAAA/revoke", {})
        assert missing.status_code == 404


async def _recover(
    client: AdminClient, env: AdminEnv, creds: Credentials, **extra: Any
) -> dict[str, Any]:
    start = await client.ok(
        "post", "/v1/admin/recovery", {"operation": extra.pop("op")}, status=201
    )
    flow = start["flow_token"]
    assert (await client.phone(flow, creds.phone)).status_code == 200
    assert (await client.google(flow, creds.primary)).status_code == 200
    assert creds.secondary is not None
    assert (await client.google(flow, creds.secondary)).status_code == 200
    if extra.pop("enrol", False):
        secret = await client.enrol(flow)
        extra["totp_code"] = code_for(secret, env.clock)
    data: dict[str, Any] = await client.ok(
        "post", "/v1/admin/recovery/request", {"flow_token": flow, **extra}, status=201
    )
    return data


async def test_recovery_from_a_replacement_phone_revokes_the_lost_one(db_urls: DbUrls) -> None:
    """No session and no old device is needed: the trusted factors and the wait are enough."""
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        lost = Device()
        tokens = await android_login(env, client, creds, lost)
        async with env.client() as replacement:
            requested = await _recover(
                replacement, env, creds, op="RESET_PASSWORD", new_password=NEW_PASSWORD
            )
            early = await replacement.post(
                f"/v1/admin/recovery/{requested['recovery_id']}/complete",
                {"completion_token": requested["completion_token"]},
            )
            assert early.status_code == 409  # the 24-hour wait
            assert (await anonymous_session(env, tokens)).status_code == 200
            env.clock.advance(24 * HOUR + 1)
            done = await replacement.post(
                f"/v1/admin/recovery/{requested['recovery_id']}/complete",
                {"completion_token": requested["completion_token"]},
            )
            assert done.status_code == 200
        assert_ended(await anonymous_session(env, tokens))
        refused = await client.post("/v1/admin/auth/android/refresh", refresh_body(tokens, lost))
        assert_ended(refused)
        rows = await execute(db_urls.migrator, "SELECT revoke_reason FROM core.admin_devices", {})
    assert rows[0][0] == "RECOVERY"


async def test_an_authenticator_reset_ends_the_app_session(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as replacement:
            requested = await _recover(
                replacement, env, creds, op="RESET_AUTHENTICATOR", enrol=True
            )
            env.clock.advance(24 * HOUR + 1)
            done = await replacement.post(
                f"/v1/admin/recovery/{requested['recovery_id']}/complete",
                {"completion_token": requested["completion_token"]},
            )
            assert done.status_code == 200
        assert_ended(await anonymous_session(env, tokens))
    assert (await session_row(db_urls, tokens.session_id))[1] == "RECOVERY"


async def test_a_lost_completion_token_never_blocks_recovery_for_good(db_urls: DbUrls) -> None:
    """The phone holding the token is lost during the wait (owner, D-105 item 8)."""
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        first = await _recover(client, env, creds, op="RESET_PASSWORD", new_password=NEW_PASSWORD)
        # While the first request can still be completed, a second one stays refused.
        blocked_start = await client.ok(
            "post", "/v1/admin/recovery", {"operation": "RECOVER_USERNAME"}, status=201
        )
        flow = blocked_start["flow_token"]
        await client.phone(flow, creds.phone)
        await client.google(flow, creds.primary)
        assert creds.secondary is not None
        await client.google(flow, creds.secondary)
        blocked = await client.post("/v1/admin/recovery/request", {"flow_token": flow})
        assert blocked.status_code == 409
        # After the completion window closes (24 + 72 hours) recovery is open again.
        env.clock.advance(96 * HOUR + 1)
        second = await _recover(
            client, env, creds, op="RESET_PASSWORD", new_password="Yet-Another-Pass-Phrase-3"
        )
        assert second["recovery_id"] != first["recovery_id"]
        rows = await execute(
            db_urls.migrator,
            "SELECT status FROM core.admin_recovery_requests WHERE public_id = :p",
            {"p": first["recovery_id"]},
        )
    assert rows[0][0] == "EXPIRED"


async def test_a_consumer_token_never_opens_an_android_session(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as consumer, _admin_env(db_urls) as env, env.client() as client:
        account = await consumer.member("consumer2")
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as other:
            for headers in (
                {HEADER: account.access_token},
                {"Authorization": f"Bearer {account.access_token}"},
                {"Authorization": f"Bearer {tokens.access}"},
                {**tokens.headers, "Authorization": f"Bearer {account.access_token}"},
            ):
                response = await other.http.get("/v1/admin/auth/session", headers=headers)
                assert response.status_code == 401, headers.keys()
            refresh = await other.post(
                "/v1/admin/auth/android/refresh",
                {
                    "session_id": tokens.session_id,
                    "refresh_token": account.refresh_token,
                    "nonce": secrets.token_urlsafe(24),
                    "proof": "A" * 88,
                },
            )
            assert refresh.status_code == 401


async def test_an_admin_can_never_use_the_android_session(db_urls: DbUrls) -> None:
    from tests.integration.admin_helpers import accept_invitation, recruit_admin  # noqa: PLC0415

    assert accept_invitation is not None
    async with super_admin(db_urls) as (env, boss, _creds), env.client() as invitee:
        admin = await recruit_admin(env, boss, invitee)
        flow = await proven_flow(invitee, admin)
        env.clock.advance(31)
        response = await invitee.post(
            "/v1/admin/auth/android/login/complete",
            {"flow_token": flow, "totp_code": code_for(admin.totp_secret, env.clock)}
            | Device().registration(flow),
        )
        assert response.status_code == 401


async def test_audit_rows_name_the_android_session_and_device(db_urls: DbUrls) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        tokens = await android_login(env, client, creds, Device())
        async with env.client() as app:
            await step_up_app(env, app, tokens, creds)
        rows = await execute(
            db_urls.migrator,
            "SELECT after_snapshot FROM audit.audit_logs WHERE action = 'admin.step_up'",
        )
    client_info = rows[-1][0]["staff_client"]
    assert client_info == {
        "type": "ANDROID",
        "session": tokens.session_id,
        "device": tokens.device_id,
    }


async def test_no_token_or_key_reaches_the_audit_log_or_the_database_in_clear(
    db_urls: DbUrls,
) -> None:
    async with _admin_env(db_urls) as env, env.client() as client:
        creds = await bootstrap(env, client)
        device = Device()
        tokens = await android_login(env, client, creds, device)
        renewed = Tokens(
            await client.ok("post", "/v1/admin/auth/android/refresh", refresh_body(tokens, device))
        )
        logged = await execute(
            db_urls.migrator,
            "SELECT string_agg(coalesce(after_snapshot::text, '') || coalesce(reason, ''), ' ') "
            "FROM audit.audit_logs",
        )
        stored = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM core.admin_session_tokens WHERE access_hash = :a "
            "OR refresh_hash = :r",
            {"a": renewed.access.encode(), "r": renewed.refresh.encode()},
        )
    for value in (tokens.access, tokens.refresh, renewed.access, renewed.refresh):
        assert value not in logged[0][0]
    assert stored[0][0] == 0


async def test_staff_tokens_are_closed_to_other_roles(db_urls: DbUrls) -> None:
    for url in (db_urls.app, db_urls.admin):
        for table in ("core.admin_devices", "core.admin_session_tokens"):
            with pytest.raises(Exception, match="permission denied"):
                await execute(url, f"SELECT count(*) FROM {table}")
