"""pHash, bands, previews (metadata stripped) and the tool runner (D-047 items 6 to 8)."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from PIL import Image

from strading.media.errors import TransientError
from strading.media.fingerprints import (
    Fingerprint,
    hamming,
    image_fingerprint,
    phash,
    sha256_file,
    to_signed64,
)
from strading.media.previews import PREVIEW_MAX_SIDE, make_preview
from strading.media.tools import ToolRunner
from tests import media_samples as s


def _hash(data: bytes) -> int:
    with Image.open(io.BytesIO(data)) as image:
        return phash(image)


def test_phash_is_stable_and_tolerates_resizing_and_recompression() -> None:
    original = s.smooth_image(seed=3)
    same = _hash(original)
    assert same == _hash(original)
    resized = io.BytesIO()
    Image.open(io.BytesIO(original)).resize((128, 96)).save(resized, format="JPEG", quality=70)
    assert hamming(same, _hash(resized.getvalue())) <= 6


def test_phash_separates_different_images() -> None:
    first = _hash(s.smooth_image(seed=1))
    checker = Image.new("L", (256, 192))
    checker.putdata([255 * ((x // 32 + y // 32) % 2) for y in range(192) for x in range(256)])
    buffer = io.BytesIO()
    checker.save(buffer, format="PNG")
    assert hamming(first, _hash(buffer.getvalue())) > 10


def test_bands_and_signed_storage_round_trip() -> None:
    value = 0xFEDCBA9876543210
    signed = to_signed64(value)
    assert signed < 0
    fingerprint = Fingerprint(kind="PHASH", value=f"{value:016x}", value_int=signed)
    assert fingerprint.bands() == [0xFE, 0xDC, 0xBA, 0x98, 0x76, 0x54, 0x32, 0x10]
    assert Fingerprint(kind="SHA256", value="x").bands() == []


def test_pigeonhole_two_hashes_within_seven_bits_share_a_band() -> None:
    base = 0x0123456789ABCDEF
    flipped = base ^ 0b1000000100000010000001000000100000010000001  # 7 bits in 7 bands
    a = Fingerprint("PHASH", "", to_signed64(base)).bands()
    b = Fingerprint("PHASH", "", to_signed64(flipped)).bands()
    assert hamming(base, flipped) == 7
    assert any(x == y for x, y in zip(a, b, strict=True))


def test_image_fingerprint_and_sha256(tmp_path: Path) -> None:
    path = s.write(tmp_path / "a.png", s.image_bytes())
    fingerprint = image_fingerprint(path)
    assert fingerprint.kind == "PHASH"
    assert len(fingerprint.value) == 16
    assert len(sha256_file(path)) == 64


def test_previews_are_bounded_jpeg_with_all_metadata_stripped(tmp_path: Path) -> None:
    source = s.write(tmp_path / "photo.jpg", s.jpeg_with_gps())
    with Image.open(source) as original:
        assert original.getexif()  # the fixture really carries EXIF (camera make, GPS)
    big = s.write(tmp_path / "big.png", s.image_bytes("PNG", (3000, 1000)))

    for src in (source, big):
        preview = make_preview(src, tmp_path / f"{src.stem}-preview.jpg")
        with Image.open(preview) as image:
            assert image.format == "JPEG"
            assert max(image.size) <= PREVIEW_MAX_SIDE
            assert not image.getexif()
            assert "icc_profile" not in image.info
            assert "exif" not in image.info
        assert b"Test Camera Maker" not in preview.read_bytes()


@pytest.mark.anyio
async def test_tool_runner_reports_missing_tools_as_transient() -> None:
    with pytest.raises(TransientError):
        await ToolRunner(timeout_seconds=5).run("definitely-not-a-real-tool-xyz")


@pytest.mark.anyio
async def test_tool_runner_captures_output_and_times_out() -> None:
    runner = ToolRunner(timeout_seconds=10)
    python = Path(sys.executable).name
    result = await runner.run(python, "-c", "print('x' * 200000)")
    assert result.returncode == 0
    assert len(result.stdout.strip()) == 200000
    with pytest.raises(TransientError):
        await ToolRunner(timeout_seconds=0.5).run(python, "-c", "import time; time.sleep(5)")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
