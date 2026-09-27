"""Previews (D-047 item 8; no watermark in P4, D-048).

* PHOTO and GRAPHIC: a JPEG of at most 1024 px on the longest side, quality 80.
* VIDEO: one poster frame, in the same form.
* Other product types get no preview in P4 (Q-044).

**All metadata is stripped** (EXIF including GPS, XMP, ICC and comments): the preview is
re-encoded from pixels only.
"""

from __future__ import annotations

from pathlib import Path

PREVIEW_MAX_SIDE = 1024
PREVIEW_QUALITY = 80
PREVIEW_MIME = "image/jpeg"
IMAGE_PREVIEW_TYPES = frozenset({"PHOTO", "GRAPHIC"})
VIDEO_PREVIEW_TYPES = frozenset({"VIDEO"})


def make_preview(source: Path, target: Path) -> Path:
    from PIL import Image, ImageOps  # noqa: PLC0415 - worker-only dependency

    with Image.open(source) as image:
        image.seek(0)
        upright = ImageOps.exif_transpose(image) or image
        rgb = upright.convert("RGB")
    rgb.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE), Image.Resampling.LANCZOS)
    # Pixels only: a fresh image carries no EXIF, XMP, ICC profile or comment.
    clean = Image.new("RGB", rgb.size)
    clean.paste(rgb)
    clean.save(target, format="JPEG", quality=PREVIEW_QUALITY, optimize=True)
    return target
