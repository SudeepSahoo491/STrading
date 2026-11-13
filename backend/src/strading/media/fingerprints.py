"""Fingerprints (PDF §5, §6; D-034, D-047 item 7). A match is a risk signal, never a verdict.

* **SHA-256** for every file (exact duplicates, version identification).
* **pHash** for images: the standard DCT perceptual hash (the ``imagehash`` algorithm:
  32x32 greyscale, 2-D DCT-II, the 8x8 low frequencies against their median), implemented with
  NumPy so the worker needs no SciPy. 64 bits, stored as 16 hex digits and as a signed BIGINT.
* **Chromaprint** for audio, where practical (``fpcalc``). The stored value is the SHA-256 of
  the fingerprint (exact matches); the compressed fingerprint is kept internally.
* **Keyframe pHash** for video, where practical: up to 8 evenly spaced frames via ``ffmpeg``.

Near-duplicate search splits each pHash into 8 bands of 8 bits. Two hashes within Hamming
distance 7 share at least one band (pigeonhole), so the band index finds every candidate.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from strading.media.errors import Rejection
from strading.media.tools import ToolRunner

if TYPE_CHECKING:
    from PIL.Image import Image

HASH_SIZE = 8
_IMAGE_SIZE = HASH_SIZE * 4
BANDS = 8
VIDEO_FRAMES = 8
_READ_CHUNK = 1 << 20


@dataclass(frozen=True, slots=True)
class Fingerprint:
    kind: str
    value: str
    value_int: int | None = None
    frame_index: int | None = None
    detail: str | None = None

    def bands(self) -> list[int]:
        if self.value_int is None:
            return []
        unsigned = self.value_int & ((1 << 64) - 1)
        return [(unsigned >> (56 - 8 * band)) & 0xFF for band in range(BANDS)]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_READ_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def to_signed64(value: int) -> int:
    return value - (1 << 64) if value >= 1 << 63 else value


def hamming(a: int, b: int) -> int:
    return ((a ^ b) & ((1 << 64) - 1)).bit_count()


@lru_cache(maxsize=1)
def _dct_matrix() -> Any:
    import numpy as np  # noqa: PLC0415 - worker-only dependency

    n = _IMAGE_SIZE
    k = np.arange(n).reshape(-1, 1)
    x = np.arange(n).reshape(1, -1)
    # Unnormalized DCT-II (as scipy.fftpack.dct with its default norm).
    return 2.0 * np.cos(np.pi * k * (2 * x + 1) / (2 * n))


def phash(image: Image) -> int:
    """The 64-bit perceptual hash of ``image`` (unsigned)."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image as PILImage  # noqa: PLC0415

    grey = image.convert("L").resize((_IMAGE_SIZE, _IMAGE_SIZE), PILImage.Resampling.LANCZOS)
    pixels = np.asarray(grey, dtype=np.float64)
    matrix = _dct_matrix()
    dct = matrix @ pixels @ matrix.T
    low = dct[:HASH_SIZE, :HASH_SIZE]
    bits = (low > np.median(low)).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value


def phash_fingerprint(
    image: Image, *, kind: str = "PHASH", frame_index: int | None = None
) -> Fingerprint:
    value = phash(image)
    return Fingerprint(
        kind=kind, value=f"{value:016x}", value_int=to_signed64(value), frame_index=frame_index
    )


def image_fingerprint(path: Path) -> Fingerprint:
    from PIL import Image as PILImage  # noqa: PLC0415

    with PILImage.open(path) as image:
        image.seek(0)
        return phash_fingerprint(image)


async def audio_fingerprint(path: Path, tools: ToolRunner) -> Fingerprint:
    result = await tools.run("fpcalc", "-json", "-length", "120", str(path))
    if result.returncode != 0:
        raise Rejection("CORRUPT", "audio does not decode", scanned=True)
    try:
        data = json.loads(result.stdout)
        compressed = str(data["fingerprint"])
    except (ValueError, KeyError, TypeError):
        raise Rejection("CORRUPT", "audio fingerprint unavailable", scanned=True) from None
    return Fingerprint(
        kind="AUDIO_CHROMAPRINT",
        value=hashlib.sha256(compressed.encode("ascii", "replace")).hexdigest(),
        detail=compressed,
    )


DEMUXERS = {
    "video/mp4": "mov",
    "video/quicktime": "mov",
    "video/webm": "matroska",
    "video/x-matroska": "matroska",
}


async def video_frames(path: Path, mime: str, tools: ToolRunner, workdir: Path) -> list[Path]:
    """Extract up to ``VIDEO_FRAMES`` evenly spaced frames as PNG files."""
    demuxer = DEMUXERS[mime]
    probe = await tools.run(
        "ffprobe",
        "-v", "error", "-protocol_whitelist", "file", "-f", demuxer,
        "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    )  # fmt: skip
    try:
        duration = float(probe.stdout.decode().strip())
    except ValueError:
        raise Rejection("CORRUPT", "video duration unreadable", scanned=True) from None
    if probe.returncode != 0 or duration <= 0:
        raise Rejection("CORRUPT", "video does not decode", scanned=True)
    frames: list[Path] = []
    for index in range(VIDEO_FRAMES):
        target = workdir / f"frame-{index}.png"
        moment = duration * (index + 0.5) / VIDEO_FRAMES
        result = await tools.run(
            "ffmpeg",
            "-v", "error", "-nostdin", "-threads", "1", "-protocol_whitelist", "file",
            "-ss", f"{moment:.3f}", "-f", demuxer, "-i", str(path),
            "-frames:v", "1", "-vf", "scale=320:-2", "-f", "image2", "-c:v", "png", "-y",
            str(target),
        )  # fmt: skip
        if result.returncode == 0 and target.exists() and target.stat().st_size > 0:
            frames.append(target)
    if not frames:
        raise Rejection("CORRUPT", "no video frame decodes", scanned=True)
    return frames


def frame_fingerprints(frames: list[Path]) -> list[Fingerprint]:
    from PIL import Image as PILImage  # noqa: PLC0415

    prints = []
    for index, frame in enumerate(frames):
        with PILImage.open(frame) as image:
            prints.append(phash_fingerprint(image, kind="VIDEO_FRAME_PHASH", frame_index=index))
    return prints
