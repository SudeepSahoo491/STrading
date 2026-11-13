"""End to end with the real Firebase Auth emulator (P3 plan: ID-token verification against
the emulator locally).

The emulator runs offline with the ``demo-strading`` project (no credentials, no network
calls to Google). The test requests an OTP, reads it from the emulator's test API, signs in
through the emulator's REST API exactly as the Firebase SDK does, and sends the resulting
unsigned ID token to ``/v1/auth/verify``.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import docker
import httpx2
import pytest

from tests.integration.auth_helpers import (
    INTEGRITY,
    PROJECT,
    AuthApi,
    api_client,
    bearer,
    build_app,
    client_info,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EMULATOR_CONTEXT = Path(__file__).resolve().parents[3] / "infra" / "local" / "firebase-emulator"
IMAGE_TAG = "strading-firebase-emulator:test"
PHONE = "+919876543210"
_API = "identitytoolkit.googleapis.com/v1"
_KEY = {"key": "demo"}  # the emulator accepts any API key value


@pytest.fixture(scope="session")
def emulator_url(docker_engine: None) -> Iterator[str]:
    docker_cli = shutil.which("docker")
    if docker_cli is None:
        pytest.fail("The docker CLI is required to build the Firebase Auth emulator image.")
    # The CLI (BuildKit, layer cache) is far faster and more reliable than the SDK's builder.
    subprocess.run(  # noqa: S603 - fixed arguments, no user input
        [docker_cli, "build", "--quiet", "--tag", IMAGE_TAG, str(EMULATOR_CONTEXT)],
        check=True,
        capture_output=True,
        timeout=600,
    )
    client = docker.from_env(timeout=60)
    container = client.containers.run(
        IMAGE_TAG, detach=True, ports={"9099/tcp": ("127.0.0.1", None)}
    )
    try:
        # A cold start of firebase-tools (node) measured 126 s on an 8 GB development
        # machine and 32 s warm; 300 s keeps the test meaningful there without hiding a
        # container that never starts.
        deadline = time.monotonic() + 300
        while b"All emulators ready" not in container.logs():
            if time.monotonic() > deadline:
                pytest.fail("The Firebase Auth emulator did not start in time.")
            time.sleep(0.5)
        container.reload()
        port = container.attrs["NetworkSettings"]["Ports"]["9099/tcp"][0]["HostPort"]
        yield f"http://127.0.0.1:{port}"
    finally:
        container.remove(force=True)


async def _emulator_id_token(base_url: str, phone: str) -> str:
    async with httpx2.AsyncClient(base_url=base_url, timeout=10) as emulator:
        sent = await emulator.post(
            f"/{_API}/accounts:sendVerificationCode",
            params=_KEY,
            json={"phoneNumber": phone, "recaptchaToken": "emulator"},
        )
        session_info = sent.json()["sessionInfo"]
        codes = await emulator.get(f"/emulator/v1/projects/{PROJECT}/verificationCodes")
        code = next(
            c["code"] for c in codes.json()["verificationCodes"] if c["sessionInfo"] == session_info
        )
        signed_in = await emulator.post(
            f"/{_API}/accounts:signInWithPhoneNumber",
            params=_KEY,
            json={"sessionInfo": session_info, "code": code},
        )
        return str(signed_in.json()["idToken"])


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with database(db_urls.app) as db, api_client(build_app(db)) as client:
        yield client


async def test_sign_up_and_sign_in_with_real_emulator_tokens(
    api: AuthApi, emulator_url: str
) -> None:
    nonce = await api.start(PHONE)
    verified = await api.client.post(
        "/v1/auth/verify",
        json={
            "firebase_id_token": await _emulator_id_token(emulator_url, PHONE),
            "nonce": nonce,
            "client": client_info(),
        },
        headers=INTEGRITY,
    )
    assert verified.status_code == 200, verified.text
    ticket = verified.json()["data"]["signup_ticket"]

    created = await api.register(ticket, "EmulatorUser")
    assert created.status_code == 201
    public_id = created.json()["data"]["user"]["public_id"]

    # A second OTP sign-in through the emulator reaches the same account.
    again = await api.client.post(
        "/v1/auth/verify",
        json={
            "firebase_id_token": await _emulator_id_token(emulator_url, PHONE),
            "nonce": await api.start(PHONE),
            "client": client_info(),
        },
        headers=INTEGRITY,
    )
    data = again.json()["data"]
    assert data["outcome"] == "SIGNED_IN"
    assert data["user"]["public_id"] == public_id
    me = await api.client.get("/v1/me", headers=bearer(data["tokens"]["access_token"]))
    assert me.json()["data"]["username"] == "EmulatorUser"
