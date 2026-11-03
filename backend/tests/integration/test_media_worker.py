"""The media-processor against real PostgreSQL, the storage emulator and ClamAV
(D-034; D-047 items 6 to 10; P4 verification: malicious fixtures).
"""

from __future__ import annotations

import asyncio
import io
import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from PIL import Image

from strading.media.clamav import ClamdScanner
from strading.media.errors import Rejection
from strading.media.objects import ObjectStore
from tests import media_samples as s
from tests.integration.conftest import Clamd, DbUrls, GcsEmulator
from tests.integration.db_helpers import execute
from tests.integration.product_helpers import (
    P4Env,
    Seller,
    media_processor,
    p4_env,
    publish_test_policies,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE, BOB = "+919876543210", "+919812345678"
REQUIRE_TOOLS = os.environ.get("STRADING_REQUIRE_MEDIA_TOOLS") == "1"


@pytest.fixture
async def env(db_urls: DbUrls, gcs_emulator: GcsEmulator, clamd: Clamd) -> AsyncIterator[P4Env]:
    await publish_test_policies(db_urls)
    async with p4_env(db_urls, gcs_emulator, clamd) as environment:
        yield environment


async def _submit_file(
    env: P4Env,
    seller: Seller,
    data: bytes,
    content_type: str,
    *,
    product_type: str = "PHOTO",
    declared: int | None = None,
    upload: bool = True,
) -> str:
    product_id = await env.api.product_id(seller, product_type)
    if upload:
        upload_id = await env.api.uploaded(
            seller, product_id, data, content_type, declared=declared
        )
    else:
        grant = await env.api.upload(seller, product_id, content_type, declared or len(data))
        upload_id = grant.json()["data"]["upload_id"]
    response = await env.api.add_version(seller, product_id, upload_id)
    assert response.status_code == 201, response.text
    return product_id


async def _version(env: P4Env, seller: Seller, product_id: str) -> dict[str, object]:
    response = await env.api.get(seller, f"/v1/products/{product_id}")
    current: dict[str, object] = response.json()["data"]["current_version"]
    return current


# ------------------------------------------------------------ malicious fixtures
@pytest.mark.parametrize(
    ("data", "content_type", "product_type", "declared", "reason"),
    [
        (s.polyglot_png_zip(), "image/png", "PHOTO", None, "POLYGLOT"),
        (s.image_bytes("JPEG"), "image/png", "PHOTO", None, "TYPE_MISMATCH"),  # wrong extension
        (s.image_bytes("PNG", (400, 300)), "image/png", "PHOTO", 100, "SIZE_EXCEEDED"),  # oversize
        (s.pe_executable(), "image/png", "PHOTO", None, "EXECUTABLE_CONTENT"),
        (s.SVG_SCRIPT, "image/svg+xml", "GRAPHIC", None, "TYPE_NOT_ALLOWED"),  # D-067
    ],
    ids=["polyglot", "content-mismatch", "oversize", "executable", "svg-with-script"],
)
async def test_malicious_fixtures_are_rejected(
    env: P4Env, data: bytes, content_type: str, product_type: str, declared: int | None, reason: str
) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(
        env, alice, data, content_type, product_type=product_type, declared=declared
    )
    assert await env.run_worker() == 1
    version = await _version(env, alice, product_id)
    assert version["status"] == "REJECTED"
    assert version["rejection_reason"] == reason
    rows = await execute(
        env.db_urls.migrator,
        "SELECT f.status, f.rejection_reason, f.bucket, u.status, f.scan_detail IS NOT NULL "
        "FROM core.product_files f JOIN core.uploads u ON u.id = f.upload_id",
    )
    assert rows == [("REJECTED", reason, "it-uploads-quarantine", "REJECTED", True)]
    if reason in {"ARCHIVE_UNSAFE", "POLYGLOT", "EXECUTABLE_CONTENT"}:
        audited = await execute(
            env.db_urls.admin,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'upload.rejected'",
        )
        assert audited == [(1,)]


async def test_archives_and_disabled_types_are_refused_at_the_grant(env: P4Env) -> None:
    """D-067: no archive and no SOFTWARE, 3D_ASSET or OTHER file is ever accepted in V1."""
    alice = await env.api.seller(ALICE, "alice")
    for product_type, content_type in (
        ("GRAPHIC", "application/zip"),
        ("SOFTWARE", "application/zip"),
        ("3D_ASSET", "model/gltf-binary"),
        ("OTHER", "application/pdf"),
    ):
        product_id = await env.api.product_id(alice, product_type)
        response = await env.api.upload(alice, product_id, content_type, 100)
        assert response.status_code == 422, (product_type, response.text)
        assert response.json()["error"]["reason"] == "TYPE_NOT_ALLOWED"


async def test_a_clean_svg_is_accepted_without_a_preview(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(
        env, alice, s.SVG_CLEAN, "image/svg+xml", product_type="GRAPHIC"
    )
    assert await env.run_worker() == 1
    version = await _version(env, alice, product_id)
    assert version["status"] == "READY"
    assert version["preview_url"] is None  # no rasterizer: SVG is never rendered server-side


async def test_eicar_is_detected_by_real_clamav(env: P4Env, tmp_path: Path) -> None:
    data = s.pdf_with_eicar()
    # The in-process worker extracts the raw EICAR member to disk for inspection: skip only
    # where the host antivirus blocks that (the same check runs in CI and in the containers).
    if s.eicar_blocked_by_host(tmp_path) or s.eicar_blocked_by_host(tmp_path, data):
        pytest.skip(
            "the host antivirus blocks EICAR files (runs in CI and in the media containers)"
        )
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, data, "application/pdf", product_type="EBOOK")
    await env.run_worker()
    version = await _version(env, alice, product_id)
    assert version["rejection_reason"] == "MALWARE_DETECTED"
    detail = await execute(
        env.db_urls.migrator, "SELECT scan_status, scan_detail FROM core.product_files"
    )
    assert detail[0][0] == "INFECTED"
    assert "Eicar" in detail[0][1]
    body = str((await env.api.get(alice, f"/v1/products/{product_id}")).json())
    assert "Eicar" not in body  # the signature name stays internal


async def test_a_claimed_upload_that_was_never_stored_is_missing(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, s.image_bytes(), "image/png", upload=False)
    await env.run_worker()
    assert (await _version(env, alice, product_id))["rejection_reason"] == "MISSING_OBJECT"


async def test_clean_files_move_out_of_quarantine(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, s.smooth_image(), "image/png")
    await env.run_worker()
    assert (await _version(env, alice, product_id))["status"] == "READY"
    rows = await execute(
        env.db_urls.migrator,
        "SELECT role, bucket, status, scan_status FROM core.product_files ORDER BY role",
    )
    assert rows == [
        ("ORIGINAL", "it-uploads-approved", "CLEAN", "CLEAN"),
        ("PREVIEW", "it-product-previews", "CLEAN", "CLEAN"),
    ]
    store = ObjectStore(emulator_host=env.gcs.endpoint)
    quarantine_key = (await execute(env.db_urls.migrator, "SELECT object_key FROM core.uploads"))[
        0
    ][0]
    target = Path(os.devnull)
    with pytest.raises(Rejection):  # deleted from quarantine after the clean copy
        await store.download("it-uploads-quarantine", quarantine_key, target, max_bytes=10**9)


# ------------------------------------------------------------------ risk signals
async def test_duplicates_create_signals_never_verdicts(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    bob = await env.api.seller(BOB, "bob")
    image = s.smooth_image(seed=9)
    first = await _submit_file(env, alice, image, "image/png")
    await env.run_worker()
    copy = await _submit_file(env, bob, image, "image/png")  # exact copy by someone else
    resized = io.BytesIO()
    Image.open(io.BytesIO(image)).resize((200, 150)).save(resized, format="JPEG", quality=85)
    near = await _submit_file(env, alice, resized.getvalue(), "image/jpeg")  # alice's own re-upload
    await env.run_worker()

    for product_id, seller in ((first, alice), (copy, bob), (near, alice)):
        assert (await _version(env, seller, product_id))[
            "status"
        ] == "READY"  # a match never rejects
    signals = await execute(
        env.db_urls.migrator,
        "SELECT s.kind, s.same_creator, p.public_id FROM core.content_match_signals s "
        "JOIN core.product_files f ON f.id = s.product_file_id "
        "JOIN core.product_versions v ON v.id = f.product_version_id "
        "JOIN core.products p ON p.id = v.product_id ORDER BY p.public_id, s.kind",
    )
    assert (("EXACT_SHA256", False, copy)) in signals
    assert (("NEAR_PHASH", False, copy)) in signals
    assert any(kind == "NEAR_PHASH" and same and pid == near for kind, same, pid in signals)

    await env.api.declare(bob, copy, {"origin_type": "ORIGINAL_CREATION", "declaration_version": 1})
    await env.api.submit(bob, copy)
    summary = await execute(
        env.db_urls.admin,
        "SELECT after_snapshot->'risk_summary' FROM audit.audit_logs "
        "WHERE action = 'product.approved_automatically'",
    )
    assert summary[0][0]["EXACT_SHA256"] == {"total": 1, "same_creator": 0}
    for response in env.api.responses:
        assert "EXACT_SHA256" not in response.text
        assert "same_creator" not in response.text


# --------------------------------------------------------- consumption guarantees
async def test_each_event_is_processed_once_even_with_concurrent_workers(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    await _submit_file(env, alice, s.smooth_image(seed=1), "image/png")
    await _submit_file(env, alice, s.smooth_image(seed=2), "image/png")
    handled = await asyncio.gather(env.run_worker(), env.run_worker(), env.run_worker())
    assert sum(handled) == 2
    assert await env.run_worker() == 0
    rows = await execute(
        env.db_urls.migrator, "SELECT count(*) FROM core.product_files WHERE role = 'ORIGINAL'"
    )
    assert rows == [(2,)]


async def test_an_expired_lease_is_reclaimed_and_a_stale_claim_changes_nothing(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, s.smooth_image(seed=4), "image/png")
    processor, consumer = media_processor(
        env.media_db, env.gcs, ClamdScanner(env.clamd.host, env.clamd.port)
    )
    stale = await consumer.claim()
    assert stale is not None
    assert await consumer.claim() is None
    await execute(
        env.db_urls.migrator,
        "UPDATE ops.event_consumptions SET lease_expires_at = now() - interval '1 second'",
    )
    fresh = await consumer.claim()
    assert fresh is not None
    assert fresh.attempts == 2
    assert await processor.handle(stale) in {"LEASE_LOST", "SKIPPED"}
    assert await processor.handle(fresh) == "CLEAN"
    assert (await _version(env, alice, product_id))["status"] == "READY"
    rows = await execute(
        env.db_urls.migrator, "SELECT status, attempts FROM ops.event_consumptions"
    )
    assert rows == [("DONE", 2)]


async def test_scanner_outages_retry_then_fail_closed(env: P4Env) -> None:
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, s.smooth_image(seed=6), "image/png")
    down = ClamdScanner("127.0.0.1", 1, timeout_seconds=2)
    assert await env.run_worker(down, max_attempts=2) == 1
    assert (await _version(env, alice, product_id))["status"] == "PROCESSING"  # never clean
    await execute(
        env.db_urls.migrator,
        "UPDATE ops.event_consumptions SET lease_expires_at = now() - interval '1 second'",
    )
    assert await env.run_worker(down, max_attempts=2) == 1
    version = await _version(env, alice, product_id)
    assert version["status"] == "FAILED"
    assert version["rejection_reason"] == "PROCESSING_FAILED"
    rows = await execute(
        env.db_urls.migrator, "SELECT status, attempts FROM ops.event_consumptions"
    )
    assert rows == [("FAILED", 2)]


# ------------------------------------------------------- video and audio: tools
def _tools_available() -> bool:
    return all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe", "fpcalc"))


@pytest.fixture
def media_tools() -> None:
    if _tools_available():
        return
    if REQUIRE_TOOLS:
        pytest.fail("ffmpeg, ffprobe and fpcalc are required (STRADING_REQUIRE_MEDIA_TOOLS=1).")
    pytest.skip("ffmpeg/fpcalc not installed here; covered in CI and the media containers.")


def _ffmpeg(tmp_path: Path, name: str, *args: str) -> bytes:
    target = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(target)], check=True)  # noqa: S603, S607
    return target.read_bytes()


async def test_video_keyframes_and_poster_preview(
    env: P4Env, tmp_path: Path, media_tools: None
) -> None:
    video = _ffmpeg(
        tmp_path,
        "v.mp4",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=3:size=320x240:rate=10",
        "-pix_fmt",
        "yuv420p",
    )
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, video, "video/mp4", product_type="VIDEO")
    await env.run_worker()
    version = await _version(env, alice, product_id)
    assert version["status"] == "READY"
    assert version["preview_url"]
    frames = await execute(
        env.db_urls.migrator,
        "SELECT count(*) FROM core.product_fingerprints WHERE kind = 'VIDEO_FRAME_PHASH'",
    )
    assert frames[0][0] >= 4


async def test_audio_chromaprint(env: P4Env, tmp_path: Path, media_tools: None) -> None:
    audio = _ffmpeg(
        tmp_path,
        "a.mp3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=5",
        "-c:a",
        "libmp3lame",
    )
    alice = await env.api.seller(ALICE, "alice")
    product_id = await _submit_file(env, alice, audio, "audio/mpeg", product_type="MUSIC")
    await env.run_worker()
    assert (await _version(env, alice, product_id))["status"] == "READY"
    prints = await execute(
        env.db_urls.migrator, "SELECT kind FROM core.product_fingerprints ORDER BY kind"
    )
    assert [p[0] for p in prints] == ["AUDIO_CHROMAPRINT", "SHA256"]
