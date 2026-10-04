"""Generated payment screenshots for the P6 evidence tests (OCR, integrity, the pipeline).

Deterministic images only: no real banking app screenshot and no personal data is ever used.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIDTH, HEIGHT = 1080, 1920


def photo(seed: int, size: tuple[int, int]) -> Image.Image:
    """A photo-like texture (an avatar or bank logo): smooth waves plus noise, non-periodic."""
    rng = np.random.default_rng(seed)
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    base = 120 + 60 * np.sin(xx / 23.0 + seed) * np.cos(yy / 31.0)
    noise = rng.normal(0, 28, (h, w))
    rgb = np.stack([base + noise, base * 0.8 + rng.normal(0, 28, (h, w)), 255 - base + noise], -1)
    image = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    return image.filter(ImageFilter.GaussianBlur(0.7))


def payment_screenshot(
    *,
    utr: str = "412345678901",
    amount: str = "2,129.00",
    route_line: str = "Paid via UPI",  # a route word, not a reference label
    payee: str = "Rahul Sharma",
    payee_vpa: str = "rahul.sharma@okaxis",
    paid_at: str = "12 Sept 2026, 10:42 am",
    seed: int = 1,
) -> Image.Image:
    """A synthetic UPI payment confirmation (portrait phone screenshot)."""
    image = Image.new("RGB", (WIDTH, HEIGHT), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 160), fill=(30, 90, 200))
    font = ImageFont.load_default(size=40)
    small = ImageFont.load_default(size=30)
    draw.text((60, 50), "Payment successful", fill=(255, 255, 255), font=font)
    lines = [
        f"Paid to {payee}",
        payee_vpa,
        f"Rs. {amount}",
        f"UTR {utr}",
        paid_at,
        route_line,
        "From: HDFC Bank 1234",
    ]
    y = 260
    for line in lines:
        draw.text((80, y), line, fill=(20, 20, 20), font=font if line.startswith("Rs") else small)
        y += 110
    image.paste(photo(seed, (300, 300)), (83, 1205))
    shadow = Image.new("L", (WIDTH, HEIGHT), 0)
    ImageDraw.Draw(shadow).rectangle((560, 1210, 1000, 1500), fill=60)
    image.paste((120, 120, 120), mask=shadow.filter(ImageFilter.GaussianBlur(18)))
    ImageDraw.Draw(image).rectangle((550, 1200, 990, 1490), fill=(255, 255, 255))
    return image


def save(
    image: Image.Image, path: Path, *, quality: int | None = None, exif: bytes | None = None
) -> Path:
    kwargs: dict[str, Any] = {}
    if quality is not None:
        kwargs["quality"] = quality
    if exif is not None:
        kwargs["exif"] = exif
    image.save(path, **kwargs)
    return path


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def jpeg_bytes(image: Image.Image, quality: int = 92) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def text_edited(base_jpeg: Path, out: Path, *, quality: int = 70) -> Path:
    """The amount line painted over and retyped, then saved again."""
    with Image.open(base_jpeg) as opened:
        edited = opened.convert("RGB")
    draw = ImageDraw.Draw(edited)
    draw.rectangle((70, 470, 700, 560), fill=(250, 250, 250))
    draw.text((80, 480), "Rs. 9,999.00", fill=(20, 20, 20), font=ImageFont.load_default(size=40))
    return save(edited, out, quality=quality)


def patch_pasted(base_jpeg: Path, out: Path, *, quality: int = 70) -> Path:
    with Image.open(base_jpeg) as opened:
        edited = opened.convert("RGB")
    edited.paste(photo(9, (300, 300)), (650, 1205))
    return save(edited, out, quality=quality)


def cloned(image: Image.Image) -> Image.Image:
    copy = image.copy()
    copy.paste(image.crop((83, 1205, 383, 1505)), (650, 1300))
    return copy


def photoshop_exif() -> bytes:
    exif = Image.Exif()
    exif[0x0131] = "Adobe Photoshop 25.0 (Windows)"
    return exif.tobytes()
