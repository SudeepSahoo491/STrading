"""Device keys end to end against real PostgreSQL (D-139, Q-064 option C): challenge,
registration, the proof of possession on sign-in, bearer requests and refresh, replay,
rotation, revocation by Google's status list and expiry.

The app runs in ``stub`` integrity mode here (the Play Integrity verifier needs Google), with a
synthetic attestation chain under a TEST root pinned into the policy. In ``play`` mode the
proof is mandatory on every call; in ``stub`` mode it is enforced once a session has a key,
which these tests cover, plus the mandatory path through a settings switch.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from strading.auth.attestation_status import AttestationStatusList
from strading.auth.device_keys import revoke_listed
from strading.auth.device_proof import b64url, canonical, key_id
from strading.db.engine import Database
from tests.attestation_fixtures import Chain, Device, chain, policy_for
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


class Phone:
    """What the app does with its Keystore key: attest with the server's challenge and sign."""

    def __init__(self, root: Chain) -> None:
        self.root = root
        self.installation = uuid.uuid4()
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.chain: Chain | None = None

    @property
    def kid(self) -> str:
        return key_id(
            self.key.public_key().public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
        )

    def attest(self, challenge: bytes, **device: Any) -> list[str]:
        self.chain = chain(
            Device(challenge=challenge, **device),
            root=(self.root.root_key, self.root.root),
            leaf_key=self.key,
        )
        return [base64.b64encode(der).decode() for der in self.chain.der()]

    def proof(
        self,
        method: str,
        path: str,
        body: bytes = b"",
        *,
        timestamp: int | None = None,
        jti: str | None = None,
        kid: str | None = None,
    ) -> dict[str, str]:
        kid = kid or self.kid
        ts = timestamp or int(datetime.now(UTC).timestamp())
        jti = jti or b64url(os.urandom(16))
        message = canonical(method=method, path=path, body=body, timestamp=ts, jti=jti, scope=kid)
        signature = self.key.sign(message, ec.ECDSA(hashes.SHA256()))
        return {"X-Device-Key": kid, "X-Device-Proof": f"{ts}.{jti}.{b64url(signature)}"}


@pytest.fixture
def root() -> Chain:
    return chain()


@pytest.fixture
async def app_db(db_urls: DbUrls) -> AsyncIterator[Database]:
    async with database(db_urls.app, pool_size=20) as db:
        yield db


@pytest.fixture
async def api(app_db: Database, root: Chain) -> AsyncIterator[AuthApi]:
    app = build_app(app_db)
    services = app.state.auth_services
    services.attestation_policy = policy_for(root)
    services.attestation_status = AttestationStatusList(initial={})
    async with api_client(app) as client:
        yield client


async def enrol(api: AuthApi, phone: Phone, **device: Any) -> httpx2.Response:
    challenge = await api.client.post(
        "/v1/device/challenge", json={"installation_id": str(phone.installation)}
    )
    assert challenge.status_code == 200, challenge.text
    data = challenge.json()["data"]
    raw = base64.b64decode(data["challenge"])
    return await api.client.post(
        "/v1/device/register",
        json={
            "installation_id": str(phone.installation),
            "challenge": data["challenge"],
            "chain": phone.attest(raw, **device),
        },
    )


async def sign_up_with_key(
    api: AuthApi, phone: Phone, number: str, username: str
) -> dict[str, Any]:
    nonce = await api.start(number)
    body = {
        "firebase_id_token": emulator_token(number),
        "nonce": nonce,
        "client": client_info(phone.installation),
    }
    raw = json.dumps(body).encode()
    verify = await api.client.post(
        "/v1/auth/verify",
        content=raw,
        headers={
            **INTEGRITY,
            "Content-Type": "application/json",
            **phone.proof("POST", "/v1/auth/verify", raw),
        },
    )
    assert verify.status_code == 200, verify.text
    ticket = verify.json()["data"]["signup_ticket"]
    body = {
        "signup_ticket": ticket,
        "username": username,
        "client": client_info(phone.installation),
    }
    raw = json.dumps(body).encode()
    created = await api.client.post(
        "/v1/auth/register",
        content=raw,
        headers={
            **INTEGRITY,
            "Content-Type": "application/json",
            **phone.proof("POST", "/v1/auth/register", raw),
        },
    )
    assert created.status_code == 201, created.text
    return dict(created.json()["data"])


async def me(api: AuthApi, token: str, headers: dict[str, str]) -> httpx2.Response:
    return await api.client.get("/v1/me", headers={**bearer(token), **headers})


# ---- enrolment ----------------------------------------------------------------------------
async def test_a_genuine_device_registers_and_the_challenge_is_single_use(
    api: AuthApi, root: Chain, db_urls: DbUrls
) -> None:
    phone = Phone(root)
    created = await enrol(api, phone)
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["key_id"] == phone.kid
    assert data["security_level"] == 1
    rows = await execute(
        db_urls.migrator,
        "SELECT root_kind, os_patch_level, revoked_at FROM core.device_keys WHERE key_id = :k",
        {"k": phone.kid},
    )
    assert rows == [("EC_CA1", 202610, None)]
    # Replaying the same registration: the challenge is consumed.
    again = await api.client.post(
        "/v1/device/register",
        json={
            "installation_id": str(phone.installation),
            "challenge": "A" * 43 + "=",
            "chain": [],
        },
    )
    assert again.status_code == 422


async def test_concurrent_registrations_consume_one_challenge_once(
    api: AuthApi, root: Chain
) -> None:
    phone = Phone(root)
    challenge = await api.client.post(
        "/v1/device/challenge", json={"installation_id": str(phone.installation)}
    )
    value = challenge.json()["data"]["challenge"]
    chain_b64 = phone.attest(base64.b64decode(value))
    body = {"installation_id": str(phone.installation), "challenge": value, "chain": chain_b64}
    results = await asyncio.gather(
        *(api.client.post("/v1/device/register", json=body) for _ in range(4))
    )
    assert sorted(r.status_code for r in results) == [201, 403, 403, 403]
    assert {r.json()["error"]["reason"] for r in results if r.status_code == 403} == {
        "CHALLENGE_INVALID"
    }


@pytest.mark.parametrize(
    "device",
    [{"locked": False}, {"attestation_level": 0}, {"packages": ("com.x",)}, {"os_patch": 202001}],
)
async def test_untrustworthy_attestations_are_refused_without_storing_a_key(
    api: AuthApi, root: Chain, db_urls: DbUrls, device: dict[str, Any]
) -> None:
    phone = Phone(root)
    refused = await enrol(api, phone, **device)
    assert refused.status_code == 403
    assert refused.json()["error"]["reason"] == "ATTESTATION_REJECTED"
    rows = await execute(db_urls.migrator, "SELECT count(*) FROM core.device_keys")
    assert rows[0][0] == 0


async def test_a_challenge_belongs_to_its_installation(api: AuthApi, root: Chain) -> None:
    phone, other = Phone(root), Phone(root)
    challenge = await api.client.post(
        "/v1/device/challenge", json={"installation_id": str(phone.installation)}
    )
    value = challenge.json()["data"]["challenge"]
    stolen = await api.client.post(
        "/v1/device/register",
        json={
            "installation_id": str(other.installation),
            "challenge": value,
            "chain": other.attest(base64.b64decode(value)),
        },
    )
    assert stolen.status_code == 403
    assert stolen.json()["error"]["reason"] == "CHALLENGE_INVALID"


async def test_registration_waits_when_googles_status_list_is_unavailable(
    api: AuthApi, root: Chain
) -> None:
    api.services.attestation_status = AttestationStatusList(
        lambda: (_ for _ in ()).throw(RuntimeError())
    )
    refused = await enrol(api, Phone(root))
    assert refused.status_code == 503


async def test_a_chain_on_the_status_list_is_refused(api: AuthApi, root: Chain) -> None:
    api.services.attestation_status = AttestationStatusList(initial={"a11ce": "REVOKED"})
    refused = await enrol(api, Phone(root))
    assert refused.status_code == 403


# ---- proof of possession ------------------------------------------------------------------
async def test_sign_in_binds_the_key_and_every_session_request_must_prove_it(
    api: AuthApi, root: Chain, db_urls: DbUrls
) -> None:
    phone = Phone(root)
    assert (await enrol(api, phone)).status_code == 201
    account = await sign_up_with_key(api, phone, ALICE, "alice")
    token = account["tokens"]["access_token"]
    rows = await execute(
        db_urls.migrator,
        "SELECT s.device_key_id = k.id, k.user_id = u.id FROM core.user_sessions s "
        "JOIN core.device_keys k ON k.key_id = :k JOIN core.users u ON u.id = s.user_id "
        "WHERE s.revoked_at IS NULL",
        {"k": phone.kid},
    )
    assert rows == [(True, True)]
    assert (await me(api, token, phone.proof("GET", "/v1/me"))).status_code == 200
    missing = await me(api, token, {})
    assert missing.status_code == 403
    assert missing.json()["error"]["code"] == "INTEGRITY_CHECK_FAILED"
    assert missing.json()["error"]["reason"] == "DEVICE_KEY_REQUIRED"
    wrong_path = await me(api, token, phone.proof("GET", "/v1/other"))
    assert wrong_path.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"


async def test_a_proof_is_accepted_once_and_only_within_the_clock_window(
    api: AuthApi, root: Chain
) -> None:
    phone = Phone(root)
    await enrol(api, phone)
    token = (await sign_up_with_key(api, phone, ALICE, "alice"))["tokens"]["access_token"]
    headers = phone.proof("GET", "/v1/me")
    assert (await me(api, token, headers)).status_code == 200
    replayed = await me(api, token, headers)
    assert replayed.status_code == 403
    assert replayed.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"
    stale = phone.proof("GET", "/v1/me", timestamp=int(datetime.now(UTC).timestamp()) - 120)
    assert (await me(api, token, stale)).status_code == 403


async def test_another_installations_key_cannot_sign_for_this_session(
    api: AuthApi, root: Chain
) -> None:
    alice, mallory = Phone(root), Phone(root)
    await enrol(api, alice)
    await enrol(api, mallory)
    token = (await sign_up_with_key(api, alice, ALICE, "alice"))["tokens"]["access_token"]
    stolen_token = await me(api, token, mallory.proof("GET", "/v1/me"))
    assert stolen_token.status_code == 403
    assert stolen_token.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"


async def test_sign_in_must_prove_the_installations_own_key(api: AuthApi, root: Chain) -> None:
    alice, mallory = Phone(root), Phone(root)
    await enrol(api, alice)
    await enrol(api, mallory)
    nonce = await api.start(ALICE)
    body = {
        "firebase_id_token": emulator_token(ALICE),
        "nonce": nonce,
        "client": client_info(alice.installation),
    }
    raw = json.dumps(body).encode()
    response = await api.client.post(
        "/v1/auth/verify",
        content=raw,
        headers={
            **INTEGRITY,
            "Content-Type": "application/json",
            **mallory.proof("POST", "/v1/auth/verify", raw),
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"


async def test_refresh_needs_the_sessions_key_and_keeps_the_token_otherwise(
    api: AuthApi, root: Chain
) -> None:
    phone = Phone(root)
    await enrol(api, phone)
    tokens = (await sign_up_with_key(api, phone, ALICE, "alice"))["tokens"]
    body = {"refresh_token": tokens["refresh_token"]}
    raw = json.dumps(body).encode()
    bare = await api.client.post(
        "/v1/auth/refresh", content=raw, headers={**INTEGRITY, "Content-Type": "application/json"}
    )
    assert bare.status_code == 403
    assert bare.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"
    proven = await api.client.post(
        "/v1/auth/refresh",
        content=raw,
        headers={
            **INTEGRITY,
            "Content-Type": "application/json",
            **phone.proof("POST", "/v1/auth/refresh", raw),
        },
    )
    assert proven.status_code == 200, proven.text  # the refresh token was not consumed above


async def test_in_play_mode_a_proof_is_mandatory_before_any_session(
    app_db: Database, root: Chain
) -> None:
    app = build_app(app_db)
    app.state.auth_services.device_proof_required = True
    app.state.auth_services.attestation_policy = policy_for(root)
    app.state.auth_services.attestation_status = AttestationStatusList(initial={})
    async with api_client(app) as api:
        bare = await api.client.post("/v1/auth/start", json={"phone": ALICE}, headers=INTEGRITY)
        assert bare.status_code == 403
        assert bare.json()["error"]["reason"] == "DEVICE_KEY_REQUIRED"
        phone = Phone(root)
        assert (await enrol(api, phone)).status_code == 201
        raw = b'{"phone": "' + ALICE.encode() + b'"}'
        started = await api.client.post(
            "/v1/auth/start",
            content=raw,
            headers={
                **INTEGRITY,
                "Content-Type": "application/json",
                **phone.proof("POST", "/v1/auth/start", raw),
            },
        )
        assert started.status_code == 200, started.text


# ---- lifecycle ----------------------------------------------------------------------------
async def test_re_enrolment_rotates_the_key_and_old_proofs_stop_working(
    api: AuthApi, root: Chain, db_urls: DbUrls
) -> None:
    phone = Phone(root)
    await enrol(api, phone)
    token = (await sign_up_with_key(api, phone, ALICE, "alice"))["tokens"]["access_token"]
    old_kid = phone.kid
    phone.key = ec.generate_private_key(ec.SECP256R1())  # the app generated a new key
    assert (await enrol(api, phone)).status_code == 201
    rows = await execute(
        db_urls.migrator,
        "SELECT revoke_reason FROM core.device_keys WHERE key_id = :k",
        {"k": old_kid},
    )
    assert rows == [("ROTATED",)]
    # The session was bound to the old key: it must be re-opened by signing in again.
    stale = await me(api, token, phone.proof("GET", "/v1/me"))
    assert stale.status_code == 403
    assert stale.json()["error"]["reason"] == "DEVICE_PROOF_INVALID"


async def test_the_status_list_sweep_revokes_listed_chains(
    api: AuthApi, app_db: Database, root: Chain
) -> None:
    phone = Phone(root)
    await enrol(api, phone)
    token = (await sign_up_with_key(api, phone, ALICE, "alice"))["tokens"]["access_token"]
    assert await revoke_listed(app_db, {"ffff": "REVOKED"}, now=datetime.now(UTC)) == 0
    assert await revoke_listed(app_db, {"a11ce": "SUSPENDED"}, now=datetime.now(UTC)) == 1
    revoked = await me(api, token, phone.proof("GET", "/v1/me"))
    assert revoked.status_code == 403
    assert revoked.json()["error"]["reason"] == "DEVICE_KEY_REQUIRED"


async def test_an_expired_key_must_be_re_attested(
    api: AuthApi, root: Chain, db_urls: DbUrls
) -> None:
    phone = Phone(root)
    await enrol(api, phone)
    token = (await sign_up_with_key(api, phone, ALICE, "alice"))["tokens"]["access_token"]
    await execute(
        db_urls.migrator,
        "UPDATE core.device_keys SET expires_at = :t WHERE key_id = :k",
        {"t": datetime.now(UTC) - timedelta(seconds=1), "k": phone.kid},
    )
    expired = await me(api, token, phone.proof("GET", "/v1/me"))
    assert expired.status_code == 403
    assert expired.json()["error"]["reason"] == "DEVICE_KEY_REQUIRED"


async def test_the_consumer_role_cannot_delete_or_rewrite_keys(db_urls: DbUrls) -> None:
    for statement in (
        "DELETE FROM core.device_keys",
        "UPDATE core.device_keys SET public_key_spki = '\\x00'",
        "UPDATE core.device_keys SET installation_id = gen_random_uuid()",
        "DELETE FROM core.device_attestation_challenges",
    ):
        with pytest.raises(Exception, match="permission denied"):
            await execute(db_urls.app, statement)
