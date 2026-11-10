"""The cloud worker services (D-127, F6, F7): only allowed invokers wake them, a wake runs the
real passes, and the scanner self-test must detect EICAR."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr

from strading.jobs.http import create_jobs_app
from strading.jobs.settings import JobsSettings
from strading.media.clamav import ScanResult
from strading.media.clamd_runtime import EICAR
from strading.media.errors import Rejection
from strading.media.http import create_media_app
from strading.media.settings import MediaSettings
from strading.ops.wakeup import PushAuthVerifier
from tests.integration.conftest import DbUrls

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

AUDIENCE = "https://worker.example.run.app"
INVOKER = "scheduler@strading-dev-uniqueid.iam.gserviceaccount.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _verifier() -> PushAuthVerifier:
    return PushAuthVerifier(
        audience=AUDIENCE, allowed_emails=[INVOKER], key_resolver=lambda _t: KEY.public_key()
    )


def _auth(email: str = INVOKER) -> dict[str, str]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": AUDIENCE,
        "email": email,
        "email_verified": True,
        "iat": now,
        "exp": now + 600,
    }
    return {"Authorization": "Bearer " + jwt.encode(claims, KEY, "RS256")}


async def _post(app: Any, path: str, headers: dict[str, str] | None = None) -> httpx2.Response:
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="https://w.test") as client:
            return await client.post(path, json={}, headers=headers or {})


async def test_the_jobs_worker_runs_a_pass_only_for_allowed_invokers(db_urls: DbUrls) -> None:
    settings = JobsSettings(env="test", database_url=SecretStr(db_urls.admin))
    app = create_jobs_app(settings, verifier=_verifier())
    assert (await _post(app, "/internal/wake")).status_code == 401
    assert (
        await _post(app, "/internal/wake", _auth("intruder@x.iam.gserviceaccount.com"))
    ).status_code == 401
    ok = await _post(app, "/internal/wake", _auth())
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "ok"
    assert {"expired", "timer_steps", "verifications"} <= set(body["counts"])


class EicarScanner:
    """A scanner that detects EICAR, with fresh signatures (the real clamd runs in the image)."""

    def __init__(self, *, detects: bool = True) -> None:
        self.detects = detects

    async def check_signatures(self) -> Any:
        from datetime import UTC, datetime  # noqa: PLC0415

        return datetime.now(UTC)

    async def scan(self, path: Path) -> ScanResult:
        if self.detects and EICAR in path.read_bytes():  # noqa: ASYNC240 - a tiny test file
            raise Rejection("MALWARE_DETECTED", "Eicar-Test-Signature")
        return ScanResult(engine="clamav")


def _media_settings(db_urls: DbUrls) -> MediaSettings:
    return MediaSettings(
        env="test",
        database_url=SecretStr(db_urls.media),
        storage_emulator_host="http://127.0.0.1:1",
        storage_bucket_quarantine="quarantine-test",
        storage_bucket_approved="approved-test",
        storage_bucket_previews="previews-test",
        clamav_host="127.0.0.1",
    )


async def test_the_media_processor_wakes_only_for_allowed_invokers(db_urls: DbUrls) -> None:
    app = create_media_app(_media_settings(db_urls), verifier=_verifier(), scanner=EicarScanner())  # type: ignore[arg-type]
    assert (await _post(app, "/internal/wake")).status_code == 401
    ok = await _post(app, "/internal/wake", _auth())
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"status": "ok", "handled": 0}


async def test_the_scanner_self_test_needs_a_real_detection(db_urls: DbUrls) -> None:
    good = create_media_app(_media_settings(db_urls), verifier=_verifier(), scanner=EicarScanner())  # type: ignore[arg-type]
    assert (await _post(good, "/internal/selftest")).status_code == 401
    passed = await _post(good, "/internal/selftest", _auth())
    assert passed.status_code == 200, passed.text
    blind = create_media_app(
        _media_settings(db_urls),
        verifier=_verifier(),
        scanner=EicarScanner(detects=False),  # type: ignore[arg-type]
    )
    assert (await _post(blind, "/internal/selftest", _auth())).status_code == 500
