"""Codec validation, the V1 upload and preview policies, and the listing step-up threshold
(D-065; owner's P6 instruction 11B and 11C).

The engine tests run ``ffmpeg``/``ffprobe`` for real where they are installed (the media image
and CI, where ``STRADING_REQUIRE_MEDIA_TOOLS=1`` makes them mandatory); they skip elsewhere.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import ValidationError

from strading.listings.policies import ListingStepUp
from strading.media.codecs import Stream, check_codecs, check_streams, parse_streams
from strading.media.errors import Rejection
from strading.media.registry import V1_FORMATS
from strading.media.tools import ToolRunner
from strading.products.policies import CodecRule, PreviewRules, UploadRules

REQUIRE_TOOLS = os.environ.get("STRADING_REQUIRE_MEDIA_TOOLS") == "1"
RULE = CodecRule(video=["h264"], audio=["aac"])
CEILING = {"max_file_bytes": 2 * 1024**3}
MIGRATION = Path(__file__).parents[1] / "migrations" / "versions" / "0008_orders_payments.py"


def _migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0008", MIGRATION)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---- stream rules ----------------------------------------------------------------------------
def test_parse_streams_reads_ffprobe_json() -> None:
    output = json.dumps(
        {"streams": [{"codec_type": "video", "codec_name": "h264"}, {"codec_type": "audio"}]}
    ).encode()
    assert parse_streams(output) == [Stream("video", "h264"), Stream("audio", "")]
    for bad in (b"not json", b"{}", b'{"streams": 3}'):
        with pytest.raises(Rejection) as caught:
            parse_streams(bad)
        assert caught.value.code == "CORRUPT"


@pytest.mark.parametrize(
    "streams",
    [
        [Stream("video", "h264"), Stream("audio", "aac")],
        [Stream("video", "h264")],  # a screen recording without sound
        [Stream("video", "h264"), Stream("audio", "aac"), Stream("data", "bin_data")],
    ],
)
def test_allowed_streams_pass(streams: list[Stream]) -> None:
    check_streams(streams, RULE)


@pytest.mark.parametrize(
    "streams",
    [
        [Stream("video", "hevc"), Stream("audio", "aac")],
        [Stream("video", "mpeg4")],
        [Stream("video", "h264"), Stream("audio", "mp3")],
        [Stream("audio", "aac")],  # no video stream at all
        [Stream("video", "h264"), Stream("subtitle", "mov_text")],
        [Stream("video", "h264"), Stream("video", "hevc")],
        [],
    ],
)
def test_disallowed_streams_are_rejected(streams: list[Stream]) -> None:
    with pytest.raises(Rejection) as caught:
        check_streams(streams, RULE)
    assert caught.value.code == "TYPE_NOT_ALLOWED"


def test_a_missing_codec_rule_fails_closed() -> None:
    with pytest.raises(Rejection) as caught:
        check_streams([Stream("video", "h264")], None)
    assert caught.value.code == "TYPE_NOT_ALLOWED"


# ---- the V1 policies seeded by migration 0008 -----------------------------------------------
def test_a_policy_allowing_video_needs_a_codec_rule() -> None:
    policy: dict[str, Any] = {"product_files": {"VIDEO": {"video/mp4": 1024}}}
    with pytest.raises(ValidationError, match="codec rule"):
        UploadRules.model_validate(policy, context=CEILING)
    policy["codecs"] = {"video/mp4": {"video": ["h264"], "audio": ["aac"]}}
    assert UploadRules.model_validate(policy, context=CEILING).codecs["video/mp4"] == RULE


def test_the_seeded_upload_policy() -> None:
    rules = UploadRules.model_validate(_migration().UPLOAD_RULES_V1, context=CEILING)
    mib = 1024 * 1024
    assert rules.allowed("PRODUCT_FILE", "PHOTO") == {
        "image/jpeg": 25 * mib,
        "image/png": 25 * mib,
        "image/webp": 25 * mib,
    }
    assert rules.allowed("PRODUCT_FILE", "VIDEO") == {
        "video/mp4": 1024 * mib,
        "video/x-matroska": 1024 * mib,
    }
    # A COURSE version is one approved asset of any V1 type (D-067).
    assert set(rules.allowed("PRODUCT_FILE", "COURSE")) == V1_FORMATS
    assert rules.allowed("PRODUCT_FILE", "EBOOK") == {"application/pdf": 100 * mib}
    assert rules.allowed("PRODUCT_FILE", "AUDIO") == {"audio/mpeg": 250 * mib}
    assert rules.allowed("PRODUCT_FILE", "GRAPHIC")["image/svg+xml"] == 25 * mib
    # D-067: SOFTWARE, 3D_ASSET and OTHER are disabled by policy (they allow nothing).
    for disabled in ("SOFTWARE", "3D_ASSET", "OTHER"):
        assert rules.allowed("PRODUCT_FILE", disabled) == {}
    # Nothing outside the V1 allowlist, anywhere; evidence is never SVG.
    groups = [*rules.product_files.values(), rules.rights_evidence, rules.additional_evidence]
    assert {fmt for group in groups for fmt in group} <= V1_FORMATS
    assert "image/svg+xml" not in rules.rights_evidence
    assert rules.allowed("RIGHTS_EVIDENCE", "")["image/png"] == 10 * mib
    assert rules.allowed("RIGHTS_EVIDENCE", "")["application/pdf"] == 25 * mib
    # The owner's payment-evidence values (D-064 item 7).
    assert rules.allowed("PAYMENT_EVIDENCE", "") == {
        "image/jpeg": 8 * mib,
        "image/png": 8 * mib,
        "image/webp": 8 * mib,
    }
    assert set(rules.allowed("PAYMENT_QR", "").values()) == {4 * mib}
    assert rules.allowed("ADDITIONAL_EVIDENCE", "")["application/pdf"] == 15 * mib
    assert rules.allowed("ADDITIONAL_EVIDENCE", "")["video/mp4"] == 50 * mib
    assert rules.codecs == {"video/mp4": RULE, "video/x-matroska": RULE}
    assert rules.archives is None  # D-067: no archives in V1
    # A deployment with a smaller worker ceiling fails closed rather than trimming limits.
    with pytest.raises(ValidationError):
        UploadRules.model_validate(
            _migration().UPLOAD_RULES_V1, context={"max_file_bytes": 100 * mib}
        )


def test_the_seeded_preview_bounds() -> None:
    rules = PreviewRules.model_validate(_migration().PREVIEW_RULES_V1)
    # PDF/eBook: the first 3 pages or 10% of them, whichever is smaller.
    assert rules.document_pages(100) == 3
    assert rules.document_pages(20) == 2
    assert rules.document_pages(5) == 0
    # Video: 30 s or 5%; audio: 30 s or 10%; whichever is smaller.
    assert rules.clip_seconds(3600, audio=False) == 30
    assert rules.clip_seconds(200, audio=False) == 10
    assert rules.clip_seconds(3600, audio=True) == 30
    assert rules.clip_seconds(120, audio=True) == 12
    assert rules.image_max_long_edge_px == 1024


@pytest.mark.parametrize(
    ("price", "required"),
    [(499_999, False), (500_000, True), (500_001, True), (1_000_000, True), (10_100, False)],
)
def test_the_listing_step_up_threshold(price: int, required: bool) -> None:
    seeded = next(p for k, p, _ in _migration().POLICIES if k == "listing.step_up")
    assert ListingStepUp.model_validate(seeded).required_for(price) is required


# ---- real ffprobe ----------------------------------------------------------------------------
@pytest.fixture
def tools() -> ToolRunner:
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        if REQUIRE_TOOLS:
            pytest.fail("ffmpeg and ffprobe are required (STRADING_REQUIRE_MEDIA_TOOLS=1).")
        pytest.skip("ffmpeg/ffprobe not installed here; covered in CI and the media image.")
    return ToolRunner(timeout_seconds=60)


def _encode(tmp_path: Path, name: str, video: str, audio: str | None) -> Path:
    target = tmp_path / name
    args = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=1:size=64x64"]
    if audio is not None:
        args += ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", audio]
    args += ["-c:v", video, "-pix_fmt", "yuv420p", "-shortest", str(target)]
    subprocess.run(args, check=True)  # noqa: S603 - fixed arguments, test fixture
    return target


@pytest.mark.anyio
async def test_real_h264_and_aac_pass(tools: ToolRunner, tmp_path: Path) -> None:
    await check_codecs(_encode(tmp_path, "ok.mp4", "libx264", "aac"), "video/mp4", RULE, tools)
    await check_codecs(_encode(tmp_path, "mute.mp4", "libx264", None), "video/mp4", RULE, tools)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("video", "audio"), [("mpeg4", "aac"), ("libx264", "libmp3lame"), ("mpeg4", None)]
)
async def test_real_other_codecs_are_rejected(
    tools: ToolRunner, tmp_path: Path, video: str, audio: str | None
) -> None:
    path = _encode(tmp_path, "other.mp4", video, audio)
    with pytest.raises(Rejection) as caught:
        await check_codecs(path, "video/mp4", RULE, tools)
    assert caught.value.code == "TYPE_NOT_ALLOWED"


@pytest.mark.anyio
async def test_real_mkv_uses_the_same_codec_rule(tools: ToolRunner, tmp_path: Path) -> None:
    good = _encode(tmp_path, "ok.mkv", "libx264", "aac")
    await check_codecs(good, "video/x-matroska", RULE, tools)
    bad = _encode(tmp_path, "vp9.mkv", "libvpx-vp9", "libopus")
    with pytest.raises(Rejection) as caught:
        await check_codecs(bad, "video/x-matroska", RULE, tools)
    assert caught.value.code == "TYPE_NOT_ALLOWED"


@pytest.mark.anyio
async def test_a_renamed_non_video_is_not_trusted(tools: ToolRunner, tmp_path: Path) -> None:
    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
    with pytest.raises(Rejection) as caught:
        await check_codecs(fake, "video/mp4", RULE, tools)
    assert caught.value.code in {"CORRUPT", "TYPE_NOT_ALLOWED"}
