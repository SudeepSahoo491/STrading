"""P4 verification with the media profile enabled (owner clarification 4, D-047 item 21).

    docker compose --profile media up --build -d
    STRADING_E2E_BASE_URL=http://127.0.0.1:8000 uv run pytest tests/e2e -m media_e2e

Everything runs as deployed locally: the API container, real Firebase Auth emulator sign-in,
signed PUTs to the storage emulator, the media-processor container (its own database login,
ffmpeg, Chromaprint) and real ClamAV. Test files, including EICAR, are sent from memory: the
host never writes them to disk. The uploads.rules and consent policies below are explicit
**test** policies published through the admin database role, never production values.
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import secrets
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from PIL import Image

from strading.audit.writer import Actor
from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.auth.integrity import STUB_PASS_TOKEN
from strading.db.engine import Database
from strading.products.policies import UPLOAD_RULES_KEY
from strading.runtime_config import publish_policy_version
from tests import media_samples as s
from tests.integration.product_helpers import (
    CONSENT_POLICY,
    DECLARATION_TEXTS,
    UPLOAD_RULES,
    file_name_for,
)

BASE_URL = os.environ.get("STRADING_E2E_BASE_URL")
FIREBASE_URL = os.environ.get("STRADING_E2E_FIREBASE_URL", "http://127.0.0.1:9099")
ADMIN_DB_URL = os.environ.get(
    "STRADING_E2E_ADMIN_DATABASE_URL",
    "postgresql+asyncpg://strading_admin_api@127.0.0.1:5432/strading",
)
COMPOSE_FILE = Path(__file__).resolve().parents[3] / "compose.yaml"
PROJECT = "demo-strading"
INTEGRITY = {"X-Integrity-Token": STUB_PASS_TOKEN}
ORIGINAL = {"origin_type": "ORIGINAL_CREATION", "declaration_version": 1}

pytestmark = [
    pytest.mark.media_e2e,
    pytest.mark.anyio,
    pytest.mark.skipif(BASE_URL is None, reason="needs `docker compose --profile media up`"),
]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _publish_test_policies() -> None:
    db = Database(ADMIN_DB_URL, pool_size=1, max_overflow=0)
    try:
        async with db.transaction() as session:
            for key, params in (
                (CONSENT_POLICY_KEY, CONSENT_POLICY),
                (UPLOAD_RULES_KEY, UPLOAD_RULES),
            ):
                await publish_policy_version(
                    session,
                    policy_key=key,
                    params=params,
                    effective_from=datetime.now(UTC) - timedelta(seconds=1),
                    actor=Actor("ADMIN", "ADM-E2E"),
                    reason="P4 media-profile verification (test policy)",
                )
    finally:
        await db.dispose()


async def _id_token(phone: str) -> str:
    api = "identitytoolkit.googleapis.com/v1"
    async with httpx2.AsyncClient(base_url=FIREBASE_URL, timeout=15) as emulator:
        sent = await emulator.post(
            f"/{api}/accounts:sendVerificationCode",
            params={"key": "demo"},
            json={"phoneNumber": phone, "recaptchaToken": "emulator"},
        )
        session_info = sent.json()["sessionInfo"]
        codes = (await emulator.get(f"/emulator/v1/projects/{PROJECT}/verificationCodes")).json()
        code = next(
            c["code"] for c in codes["verificationCodes"] if c["sessionInfo"] == session_info
        )
        signed_in = await emulator.post(
            f"/{api}/accounts:signInWithPhoneNumber",
            params={"key": "demo"},
            json={"sessionInfo": session_info, "code": code},
        )
        return str(signed_in.json()["idToken"])


class Client:
    def __init__(self, http: httpx2.AsyncClient) -> None:
        self.http = http
        self.token = ""
        self.responses: list[httpx2.Response] = []

    async def request(
        self, method: str, path: str, *, json: Any = None, key: bool = False
    ) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {self.token}"}
        if key:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        response = await self.http.request(method, path, json=json, headers=headers)
        self.responses.append(response)
        return response

    async def sign_up(self) -> None:
        phone = f"+9198{secrets.randbelow(10**8):08d}"
        start = await self.http.post("/v1/auth/start", json={"phone": phone}, headers=INTEGRITY)
        client = {
            "installation_id": str(uuid.uuid4()),
            "platform": "ANDROID",
            "app_version": "1.0.0",
        }
        verified = await self.http.post(
            "/v1/auth/verify",
            json={
                "firebase_id_token": await _id_token(phone),
                "nonce": start.json()["data"]["nonce"],
                "client": client,
            },
            headers=INTEGRITY,
        )
        ticket = verified.json()["data"]["signup_ticket"]
        registered = await self.http.post(
            "/v1/auth/register",
            json={
                "signup_ticket": ticket,
                "username": f"e2e{secrets.token_hex(4)}",
                "client": client,
            },
            headers=INTEGRITY,
        )
        assert registered.status_code == 201, registered.text
        self.token = registered.json()["data"]["tokens"]["access_token"]
        for document, version in CONSENT_POLICY["documents"].items():
            accepted = await self.request(
                "POST", "/v1/consents", json={"document_type": document, "version": version}
            )
            assert accepted.status_code == 200, accepted.text

    async def submit_file(
        self, product_type: str, data: bytes, content_type: str, *, declared: int | None = None
    ) -> str:
        created = await self.request(
            "POST",
            "/v1/products",
            json={"title": f"E2E {product_type}", "product_type": product_type},
            key=True,
        )
        assert created.status_code == 201, created.text
        product_id = str(created.json()["data"]["product_id"])
        body = {
            "purpose": "PRODUCT_FILE",
            "product_id": product_id,
            "content_type": content_type,
            "file_name": file_name_for(content_type),
            "size_bytes": declared or len(data),
        }
        grant = (await self.request("POST", "/v1/uploads", json=body, key=True)).json()["data"]
        async with httpx2.AsyncClient(timeout=60) as storage:
            stored = await storage.put(
                grant["signed_put_url"], content=data, headers=grant["required_headers"]
            )
        assert stored.status_code == 200, stored.text
        version = await self.request(
            "POST",
            f"/v1/products/{product_id}/versions",
            json={"upload_id": grant["upload_id"]},
            key=True,
        )
        assert version.status_code == 201, version.text
        return product_id

    async def wait_processed(self, product_id: str, limit: float = 180) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + limit
        while True:
            view = (await self.request("GET", f"/v1/products/{product_id}")).json()["data"]
            current: dict[str, Any] = view["current_version"]
            if current["status"] != "PROCESSING":
                return current
            if asyncio.get_running_loop().time() > deadline:
                pytest.fail(
                    f"{product_id} still PROCESSING after {limit} s: is the media profile up?"
                )
            await asyncio.sleep(2)


@pytest.fixture
async def seller() -> AsyncIterator[Client]:
    assert BASE_URL is not None
    async with httpx2.AsyncClient(base_url=BASE_URL, timeout=30) as http:
        ready = await http.get("/health/ready")
        assert ready.status_code == 200, ready.text
        await _publish_test_policies()
        client = Client(http)
        await client.sign_up()
        yield client


def _container_media(command: str, output: str) -> bytes:
    """Generate a sample inside the media-processor container (it has ffmpeg)."""
    docker = shutil.which("docker")
    if docker is None:
        pytest.fail("The docker CLI is required for the media-profile verification.")
    result = subprocess.run(  # noqa: S603 - fixed arguments, no user input
        [docker, "compose", "-f", str(COMPOSE_FILE), "--profile", "media", "exec", "-T",
         "media-processor",
         "sh", "-c", f"{command} && cat {output} && rm -f {output}"],
        check=True, capture_output=True, timeout=180,
    )  # fmt: skip
    return result.stdout


async def test_clean_photo_is_processed_declared_and_submitted(seller: Client) -> None:
    policy = (await seller.request("GET", "/v1/rights-declarations/current")).json()["data"]
    assert policy == {"version": 1, "texts": DECLARATION_TEXTS}
    product_id = await seller.submit_file("PHOTO", s.jpeg_with_gps(), "image/jpeg")
    version = await seller.wait_processed(product_id)
    assert version["status"] == "READY"
    async with httpx2.AsyncClient() as storage:
        preview = await storage.get(version["preview_url"])
    assert preview.status_code == 200
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.format == "JPEG"
        assert not image.getexif()  # GPS and camera data stripped
    assert (
        await seller.request(
            "POST", f"/v1/products/{product_id}/rights-declaration", json=ORIGINAL, key=True
        )
    ).status_code == 200
    submitted = await seller.request("POST", f"/v1/products/{product_id}/submit", key=True)
    assert submitted.status_code == 200, submitted.text
    # D-118 item 4: an ORIGINAL product is approved at submit once its checks passed.
    assert submitted.json()["data"]["status"] == "APPROVED"


@pytest.mark.parametrize(
    ("product_type", "data", "content_type", "declared", "reason"),
    [
        # D-067: V1 formats only; EICAR hidden in a PDF stream (ClamAV extracts it).
        ("EBOOK", s.pdf_with_eicar(), "application/pdf", None, "MALWARE_DETECTED"),
        ("PHOTO", s.polyglot_png_zip(), "image/png", None, "POLYGLOT"),
        ("PHOTO", s.image_bytes("JPEG"), "image/png", None, "TYPE_MISMATCH"),
        ("PHOTO", s.image_bytes("PNG", (400, 300)), "image/png", 100, "SIZE_EXCEEDED"),
        ("PHOTO", s.pe_executable(), "image/png", None, "EXECUTABLE_CONTENT"),
        ("GRAPHIC", s.SVG_SCRIPT, "image/svg+xml", None, "TYPE_NOT_ALLOWED"),
    ],
    ids=["eicar", "polyglot", "content-mismatch", "oversize", "executable", "svg-script"],
)
async def test_malicious_fixtures_are_rejected_by_the_deployed_pipeline(
    seller: Client,
    product_type: str,
    data: bytes,
    content_type: str,
    declared: int | None,
    reason: str,
) -> None:
    product_id = await seller.submit_file(product_type, data, content_type, declared=declared)
    version = await seller.wait_processed(product_id)
    assert version["status"] == "REJECTED"
    assert version["rejection_reason"] == reason


async def test_archives_and_disabled_types_are_refused_at_the_grant(seller: Client) -> None:
    """D-067: no archive, and nothing for SOFTWARE, 3D_ASSET or OTHER, in V1."""
    for product_type, content_type in (
        ("GRAPHIC", "application/zip"),
        ("SOFTWARE", "application/zip"),
        ("3D_ASSET", "model/gltf-binary"),
        ("OTHER", "application/pdf"),
    ):
        created = await seller.request(
            "POST",
            "/v1/products",
            json={"title": f"E2E {product_type}", "product_type": product_type},
            key=True,
        )
        assert created.status_code == 201, created.text
        body = {
            "purpose": "PRODUCT_FILE",
            "product_id": created.json()["data"]["product_id"],
            "content_type": content_type,
            "file_name": "upload.bin",
            "size_bytes": 100,
        }
        refused = await seller.request("POST", "/v1/uploads", json=body, key=True)
        assert refused.status_code == 422, (product_type, refused.text)
        assert refused.json()["error"]["reason"] == "TYPE_NOT_ALLOWED"


async def test_video_keyframes_and_audio_chromaprint(seller: Client) -> None:
    # Paths inside the worker container (its /tmp is a private tmpfs), not on this host.
    video_path, audio_path = "/tmp/e2e.mp4", "/tmp/e2e.mp3"  # noqa: S108
    video = _container_media(
        "ffmpeg -v error -y -f lavfi -i testsrc=duration=3:size=320x240:rate=10 "
        f"-pix_fmt yuv420p {video_path}",
        video_path,
    )
    audio = _container_media(
        f"ffmpeg -v error -y -f lavfi -i sine=frequency=440:duration=5 -c:a libmp3lame "
        f"{audio_path}",
        audio_path,
    )
    video_id = await seller.submit_file("VIDEO", video, "video/mp4")
    audio_id = await seller.submit_file("MUSIC", audio, "audio/mpeg")
    video_version = await seller.wait_processed(video_id)
    assert video_version["status"] == "READY"
    assert video_version["preview_url"]
    assert (await seller.wait_processed(audio_id))["status"] == "READY"
    kinds = {
        pid: {
            k
            for f in (await seller.request("GET", f"/v1/products/{pid}/fingerprints")).json()[
                "data"
            ]["files"]
            for k in f["kinds"]
        }
        for pid in (video_id, audio_id)
    }
    assert "VIDEO_FRAME_PHASH" in kinds[video_id]
    assert "AUDIO_CHROMAPRINT" in kinds[audio_id]


async def test_only_signed_urls_leave_the_api(seller: Client) -> None:
    product_id = await seller.submit_file("PHOTO", s.smooth_image(seed=11), "image/png")
    await seller.wait_processed(product_id)
    for path in ("", "/rights", "/provenance", "/fingerprints"):
        await seller.request("GET", f"/v1/products/{product_id}{path}")
    checked = 0
    for response in seller.responses:
        for url in re.findall(r"https?://[^\s\"']+", response.text):
            query = parse_qs(urlparse(url).query)
            assert "X-Goog-Signature" in query, url
            checked += 1
        assert "strading-local-uploads-approved" not in response.text
    assert checked >= 1
