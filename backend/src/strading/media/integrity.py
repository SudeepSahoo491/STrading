"""EvidenceIntegrityService: risk signals of possible screenshot editing (owner decision D-060).

**Signals, not verdicts.** This never declares that an image is fake, metadata is never proof,
and **no method here can reliably detect every AI-generated or AI-edited screenshot** (nor
every careful manual edit: a digit retyped in the same font can leave no trace). The result
only decides whether the order may complete automatically or must go to staff: anything
suspicious, contradictory or uncertain goes to ``UNDER_REVIEW`` (D-060), never to rejection.

Checks (where the format allows them):

* ``EDITING_SOFTWARE_METADATA``: an EXIF ``Software`` tag naming an image editor.
* ``ELA_REGION_INCONSISTENT`` (JPEG): error-level analysis on luminance. The image is re-saved
  at its own estimated quality; content that already went through that compression barely
  changes, content pasted in afterwards changes more. The error is normalized by each block's
  edge energy and compared with the rest of the image (a suspicious local pixel region).
* ``LOW_QUALITY_RECOMPRESSION`` (JPEG): an estimated quality below 60 means repeated saving;
  below 50 error-level analysis is not reliable, so such an image always goes to review.
* ``RE_ENCODED_FROM_JPEG`` (PNG and other lossless formats): the background colour carries
  JPEG ringing noise instead of staying exact, i.e. the "screenshot" went through a lossy
  editor or was re-saved.
* ``CLONE_REGION``: copy-move detection. Dense, textured (non-text) blocks that repeat
  elsewhere with one common shift form a duplicated region. Flat areas and two-tone text are
  excluded, so repeated interface text does not trigger it; small duplicated glyphs are below
  what it can see.
* ``ANALYSIS_LIMITED``: the image is too small or could not be decoded for analysis.

Reuse against earlier evidence is checked by the matcher, which has the database: the same
file (SHA-256) on another order, or a reference read by OCR that belongs to another order. A
perceptual hash is stored for staff but blocks nothing: different payments made through the
same app layout have (nearly) the same perceptual hash, so it cannot tell them apart.

**Not attempted, because it is not reliable on screenshots:** block-grid tests for cropping or
resampling (interface text on a fixed line grid dominates them and produced false positives on
clean images in tuning) and text-rendering or layout comparisons (there is no trustworthy
reference template per banking app). A digit retyped in the same font leaves no reliable pixel
trace. These limits are why an uncertain result never completes automatically.

The score is the sum of the signal weights (0–100). Status: ``SUSPICIOUS`` at 40 or more,
``INCONCLUSIVE`` at 20 or more or when the analysis was limited, ``CLEAN`` below 20, ``FAILED``
when the image could not be analysed at all.

**Warnings (owner, D-119).** Re-saving, recompression and editor metadata are common on genuine
screenshots (3 of the owner's 10 real ones were held for them alone), so they weigh 0: they are
recorded as ``WARNING`` signals for staff and never hold an order by themselves. The accepted cost:
a heavily recompressed image (quality below 50) cannot be checked by error-level analysis, so an
edit in it is found only by the clone check, the reuse checks and the comparison with the other
party's evidence.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    import numpy as np
    from PIL import Image as PILImage

ANALYSIS_VERSION: Final = "2"  # D-119: re-saving and metadata are warnings only
SUSPICIOUS_SCORE: Final = 40
REVIEW_SCORE: Final = 20
MIN_SIDE: Final = 200
CLONE_MAX_SIDE: Final = 800
ELA_MIN_BLOCKS: Final = 6
CLONE_MIN_PAIRS: Final = 60
REENCODE_NOISE: Final = 0.011
ELA_MIN_QUALITY: Final = 50
_EDITORS: Final = (
    "photoshop",
    "gimp",
    "snapseed",
    "picsart",
    "canva",
    "lightroom",
    "pixlr",
    "paint.net",
    "affinity",
    "facetune",
    "inshot",
    "polarr",
    "fotor",
    "meitu",
)
_WEIGHTS: Final[dict[str, int]] = {
    "EDITING_SOFTWARE_METADATA": 0,
    "ELA_REGION_INCONSISTENT": 40,
    "LOW_QUALITY_RECOMPRESSION": 0,
    "RE_ENCODED_FROM_JPEG": 0,
    "CLONE_REGION": 40,
    "ANALYSIS_LIMITED": 0,
}
# What staff see beside each signal (D-119): a WARNING never holds an order by itself, EVIDENCE
# is a pixel-level sign of a pasted or copied region, LIMITED means the image could not be fully
# analysed (that alone makes the result uncertain).
_KINDS: Final[dict[str, str]] = {
    "EDITING_SOFTWARE_METADATA": "WARNING",
    "ELA_REGION_INCONSISTENT": "EVIDENCE",
    "LOW_QUALITY_RECOMPRESSION": "WARNING",
    "RE_ENCODED_FROM_JPEG": "WARNING",
    "CLONE_REGION": "EVIDENCE",
    "ANALYSIS_LIMITED": "LIMITED",
}
_STANDARD_LUMA: Final = (
    16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
    14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
    18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
    49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99,
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class IntegrityReport:
    status: str  # CLEAN, SUSPICIOUS, INCONCLUSIVE, FAILED
    risk_score: int
    signals: list[dict[str, Any]] = field(default_factory=list)


def _signal(code: str, **detail: Any) -> dict[str, Any]:
    return {"code": code, "weight": _WEIGHTS[code], "kind": _KINDS[code], **detail}


def _editor_signal(image: PILImage.Image) -> dict[str, Any] | None:
    try:
        software = str(image.getexif().get(0x0131, "") or "")
    except (OSError, ValueError):
        return None
    lowered = software.lower()
    for editor in _EDITORS:
        if editor in lowered:
            return _signal("EDITING_SOFTWARE_METADATA", editor=editor)
    return None


def jpeg_quality(image: PILImage.Image) -> int | None:
    """An estimate of the libjpeg quality from the luminance quantization table."""
    tables = getattr(image, "quantization", None)
    if not tables or 0 not in tables:
        return None
    table: list[int] = [int(value) for value in tables[0]]
    ratio = sum(table) / sum(_STANDARD_LUMA) * 100
    quality: float = 100 - ratio / 2 if ratio <= 100 else 5000 / ratio
    return max(1, min(100, round(quality)))


def _luma(image: PILImage.Image) -> np.ndarray[Any, Any]:
    import numpy as np  # noqa: PLC0415 - worker-only dependency

    return np.asarray(image.convert("YCbCr").getchannel(0), dtype=np.float32)


def background_noise(image: PILImage.Image) -> float | None:
    """Among pixels close to the dominant (background) colour, the share that is not exactly
    that colour. A lossless screenshot keeps its background exact apart from thin anti-aliased
    edges; a PNG that went through JPEG carries ringing noise all around its content.
    ``None`` when there is no dominant flat colour to measure (e.g. a photo)."""
    import numpy as np  # noqa: PLC0415

    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    if max(rgb.shape[:2]) > 1600:
        rgb = rgb[::2, ::2]
    packed = (
        (rgb[..., 0].astype(np.int32) << 16) | (rgb[..., 1].astype(np.int32) << 8) | rgb[..., 2]
    )
    values, counts = np.unique(packed, return_counts=True)
    mode = int(values[counts.argmax()])
    colour = np.array([(mode >> 16) & 255, (mode >> 8) & 255, mode & 255], dtype=np.int16)
    distance = np.abs(rgb - colour).max(axis=-1)
    near = distance <= 12
    if near.mean() < 0.2:
        return None
    # Ringing is pixel-to-pixel jitter; smooth shadows and gradients are not counted.
    luma = rgb.mean(axis=-1)
    jitter = np.zeros_like(luma)
    jitter[1:-1, 1:-1] = np.abs(
        4 * luma[1:-1, 1:-1] - luma[:-2, 1:-1] - luma[2:, 1:-1] - luma[1:-1, :-2] - luma[1:-1, 2:]
    )
    return float((near & (distance > 0) & (jitter >= 3)).sum() / near.sum())


def _reencode_signal(image: PILImage.Image) -> dict[str, Any] | None:
    noise = background_noise(image)
    if noise is not None and noise >= REENCODE_NOISE:
        return _signal("RE_ENCODED_FROM_JPEG", background_noise=round(noise, 3))
    return None


def _largest_cluster(mask: np.ndarray[Any, Any]) -> int:
    """Size of the largest 4-connected group of ``True`` cells."""
    seen = mask.copy()
    rows, cols = mask.shape
    best = 0
    for r in range(rows):
        for c in range(cols):
            if not seen[r, c]:
                continue
            stack = [(r, c)]
            seen[r, c] = False
            size = 0
            while stack:
                y, x = stack.pop()
                size += 1
                for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                    if 0 <= ny < rows and 0 <= nx < cols and seen[ny, nx]:
                        seen[ny, nx] = False
                        stack.append((ny, nx))
            best = max(best, size)
    return best


def _block_means(values: np.ndarray[Any, Any], block: int) -> np.ndarray[Any, Any]:
    rows, cols = values.shape[0] // block, values.shape[1] // block
    trimmed = values[: rows * block, : cols * block]
    # Typing only (numpy 2.3's stubs type .mean as Any); the computation is unchanged.
    means: np.ndarray[Any, Any] = trimmed.reshape(rows, block, cols, block).mean(axis=(1, 3))
    return means


def ela_cluster(image: PILImage.Image, quality: int | None) -> int | None:
    """The largest compact group of blocks with an outlying error level (``None`` when the
    analysis does not apply)."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image  # noqa: PLC0415

    if quality is None or quality >= 97 or quality < ELA_MIN_QUALITY:
        # Nothing meaningful to compare against, or too coarse for a reliable comparison
        # (a very low quality is itself a review signal).
        return None
    rgb = image.convert("RGB")
    buffer = io.BytesIO()
    rgb.save(buffer, format="JPEG", quality=quality)
    buffer.seek(0)
    luma = _luma(rgb)
    with Image.open(buffer) as resaved:
        diff = np.abs(luma - _luma(resaved))
    block = 16
    if luma.shape[0] // block < 4 or luma.shape[1] // block < 4:
        return None
    gradient = np.zeros_like(luma)
    gradient[:, 1:] += np.abs(np.diff(luma, axis=1))
    gradient[1:, :] += np.abs(np.diff(luma, axis=0))
    error = _block_means(diff, block)
    edges = _block_means(gradient, block)
    textured = edges > 2.0  # flat blocks carry no evidence either way
    if textured.sum() < 12:
        return None
    ratio = np.where(textured, error / (edges + 4.0), 0.0)
    values = ratio[textured]
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median))) or 1e-3
    outliers = textured & ((ratio - median) / mad > 8.0) & (ratio > median * 2.5) & (error > 1.0)
    cluster = _largest_cluster(outliers)
    return cluster if cluster <= textured.sum() * 0.4 else 0


def _ela_signal(image: PILImage.Image, quality: int | None) -> dict[str, Any] | None:
    cluster = ela_cluster(image, quality)
    if cluster is not None and cluster >= ELA_MIN_BLOCKS:
        return _signal("ELA_REGION_INCONSISTENT", blocks=int(cluster))
    return None


def clone_best(luma: np.ndarray[Any, Any]) -> tuple[int, tuple[int, int]]:
    """Dense copy-move search over textured, non-text blocks (stride 2, 12×12 blocks): the
    number of block pairs sharing the most common shift, and that shift in pixels."""
    import numpy as np  # noqa: PLC0415
    from numpy.lib.stride_tricks import sliding_window_view  # noqa: PLC0415

    size, stride = 12, 2
    if luma.shape[0] < size * 4 or luma.shape[1] < size * 4:
        return 0, (0, 0)
    windows = sliding_window_view(luma, (size, size))[::stride, ::stride]
    rows, cols = windows.shape[:2]
    blocks = windows.reshape(rows * cols, size * size)
    low = blocks.min(axis=1, keepdims=True)
    high = blocks.max(axis=1, keepdims=True)
    span = high - low
    near_extremes = ((blocks <= low + 0.2 * span) | (blocks >= high - 0.2 * span)).mean(axis=1)
    # Textured and not two-tone: photos, logos and gradients, never plain interface text.
    textured = (blocks.std(axis=1) >= 12.0) & (near_extremes <= 0.55)
    candidates = np.flatnonzero(textured)
    if candidates.size < 16:
        return 0, (0, 0)
    cells = blocks[candidates].reshape(-1, 3, 4, 3, 4).mean(axis=(2, 4)).reshape(-1, 9)
    quantized = (
        np.clip(np.round((cells - cells.mean(axis=1, keepdims=True)) / 8.0), -15, 15).astype(
            np.int64
        )
        + 15
    )
    keys = np.zeros(candidates.size, dtype=np.int64)
    for i in range(9):
        keys |= quantized[:, i] << (5 * i)
    order = np.argsort(keys, kind="stable")
    sorted_keys = keys[order]
    groups = np.split(candidates[order], np.flatnonzero(np.diff(sorted_keys)) + 1)
    shifts: dict[tuple[int, int], int] = {}
    min_distance = 24 // stride
    for group in groups:
        if not 2 <= group.size <= 8:
            continue  # singletons, and patterns too common to mean a copy
        positions = [divmod(int(index), cols) for index in group]
        for i, (r1, c1) in enumerate(positions):
            for r2, c2 in positions[i + 1 :]:
                dr, dc = r2 - r1, c2 - c1
                if dr * dr + dc * dc < min_distance * min_distance:
                    continue
                key = (dr, dc) if (dr, dc) > (0, 0) else (-dr, -dc)
                shifts[key] = shifts.get(key, 0) + 1
    if not shifts:
        return 0, (0, 0)
    (dr, dc), count = max(shifts.items(), key=lambda item: item[1])
    return int(count), (dr * stride, dc * stride)


def _clone_signal(luma: np.ndarray[Any, Any]) -> dict[str, Any] | None:
    count, shift = clone_best(luma)
    if count >= CLONE_MIN_PAIRS:
        return _signal("CLONE_REGION", blocks=count, shift=list(shift))
    return None


def analyze(path: Path, mime: str) -> IntegrityReport:
    """Analyse one clean, validated image. Pure of storage and database."""
    from PIL import Image, ImageOps, UnidentifiedImageError  # noqa: PLC0415

    try:
        with Image.open(path) as image:
            image.load()
            signals: list[dict[str, Any]] = []
            editor = _editor_signal(image)
            if editor is not None:
                signals.append(editor)
            if min(image.size) < MIN_SIDE:
                signals.append(_signal("ANALYSIS_LIMITED", reason="too_small"))
                return _report(signals, limited=True)
            is_jpeg = mime == "image/jpeg"
            quality = jpeg_quality(image) if is_jpeg else None
            if quality is not None and quality < 60:
                signals.append(_signal("LOW_QUALITY_RECOMPRESSION", quality=quality))
            upright = ImageOps.exif_transpose(image)
            if is_jpeg:
                ela = _ela_signal(upright, quality)
                if ela is not None:
                    signals.append(ela)
            else:
                reencoded = _reencode_signal(upright)
                if reencoded is not None:
                    signals.append(reencoded)
            working = upright
            if max(working.size) > CLONE_MAX_SIDE:
                scale = CLONE_MAX_SIDE / max(working.size)
                working = working.resize(
                    (max(1, int(working.width * scale)), max(1, int(working.height * scale)))
                )
            clone = _clone_signal(_luma(working))
            if clone is not None:
                signals.append(clone)
    except (UnidentifiedImageError, OSError, ValueError):
        return IntegrityReport("FAILED", 0, [_signal("ANALYSIS_LIMITED", reason="undecodable")])
    return _report(signals, limited=False)


def _report(signals: list[dict[str, Any]], *, limited: bool) -> IntegrityReport:
    score = min(100, sum(int(s["weight"]) for s in signals))
    if score >= SUSPICIOUS_SCORE:
        status = "SUSPICIOUS"
    elif score >= REVIEW_SCORE or limited:
        status = "INCONCLUSIVE"
    else:
        status = "CLEAN"
    return IntegrityReport(status, score, signals)
