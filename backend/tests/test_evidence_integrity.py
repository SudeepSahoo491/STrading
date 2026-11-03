"""EvidenceIntegrityService (D-060): risk signals on generated screenshots.

Signals, never verdicts: the only consequence of a signal is that the order cannot complete
automatically and staff look at it. These tests also pin the honest limits (what is not
attempted) so they are not silently claimed later.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from strading.media.integrity import IntegrityReport, analyze
from tests.evidence_images import (
    cloned,
    patch_pasted,
    payment_screenshot,
    photoshop_exif,
    save,
    text_edited,
)


def codes(report: IntegrityReport) -> set[str]:
    return {signal["code"] for signal in report.signals}


def kinds(report: IntegrityReport) -> dict[str, str]:
    return {signal["code"]: signal["kind"] for signal in report.signals}


@pytest.fixture(scope="module")
def base() -> Image.Image:
    return payment_screenshot()


@pytest.mark.parametrize(
    ("name", "quality", "mime"),
    [
        ("clean.png", None, "image/png"),
        ("q92.jpg", 92, "image/jpeg"),
        ("q70.jpg", 70, "image/jpeg"),
    ],
)
def test_a_clean_screenshot_is_clean(
    tmp_path: Path, base: Image.Image, name: str, quality: int | None, mime: str
) -> None:
    report = analyze(save(base, tmp_path / name, quality=quality), mime)
    assert (report.status, report.risk_score, report.signals) == ("CLEAN", 0, [])


def test_a_dark_mode_screenshot_is_clean(tmp_path: Path, base: Image.Image) -> None:
    dark = Image.eval(base, lambda value: 255 - value)
    assert analyze(save(dark, tmp_path / "dark.png"), "image/png").status == "CLEAN"


def test_retyped_text_in_a_jpeg_is_a_suspicious_region(tmp_path: Path, base: Image.Image) -> None:
    original = save(base, tmp_path / "q70.jpg", quality=70)
    report = analyze(text_edited(original, tmp_path / "edited.jpg"), "image/jpeg")
    assert "ELA_REGION_INCONSISTENT" in codes(report)
    assert report.status == "SUSPICIOUS"


def test_a_pasted_patch_is_a_suspicious_region(tmp_path: Path, base: Image.Image) -> None:
    original = save(base, tmp_path / "q70.jpg", quality=70)
    report = analyze(patch_pasted(original, tmp_path / "pasted.jpg"), "image/jpeg")
    assert "ELA_REGION_INCONSISTENT" in codes(report)


@pytest.mark.parametrize(
    ("name", "quality", "mime"), [("c.png", None, "image/png"), ("c.jpg", 85, "image/jpeg")]
)
def test_a_cloned_region_is_detected(
    tmp_path: Path, base: Image.Image, name: str, quality: int | None, mime: str
) -> None:
    report = analyze(save(cloned(base), tmp_path / name, quality=quality), mime)
    assert "CLONE_REGION" in codes(report)
    assert report.status == "SUSPICIOUS"
    clone = next(s for s in report.signals if s["code"] == "CLONE_REGION")
    assert clone["blocks"] >= 60


@pytest.mark.parametrize("quality", [35, 75])
def test_a_png_that_went_through_jpeg_is_re_encoded(
    tmp_path: Path, base: Image.Image, quality: int
) -> None:
    lossy = save(base, tmp_path / "lossy.jpg", quality=quality)
    with Image.open(lossy) as opened:
        png = save(opened.convert("RGB"), tmp_path / "re.png")
    report = analyze(png, "image/png")
    assert "RE_ENCODED_FROM_JPEG" in codes(report)
    # D-119: re-saving alone is a warning for staff, never a hold.
    assert (report.status, report.risk_score) == ("CLEAN", 0)
    assert kinds(report)["RE_ENCODED_FROM_JPEG"] == "WARNING"


def test_editing_software_metadata_is_a_warning_not_proof(
    tmp_path: Path, base: Image.Image
) -> None:
    report = analyze(
        save(base, tmp_path / "ps.jpg", quality=92, exif=photoshop_exif()), "image/jpeg"
    )
    assert "EDITING_SOFTWARE_METADATA" in codes(report)
    assert report.status == "CLEAN"  # D-119: metadata alone never holds an order
    assert kinds(report)["EDITING_SOFTWARE_METADATA"] == "WARNING"


def test_very_low_quality_is_a_warning(tmp_path: Path, base: Image.Image) -> None:
    report = analyze(save(base, tmp_path / "q30.jpg", quality=30), "image/jpeg")
    assert codes(report) == {"LOW_QUALITY_RECOMPRESSION"}
    assert report.status == "CLEAN"  # D-119


def test_a_warning_does_not_hide_an_edit(tmp_path: Path, base: Image.Image) -> None:
    # A pasted region in a re-saved screenshot with editor metadata is still suspicious.
    original = save(base, tmp_path / "q70.jpg", quality=70, exif=photoshop_exif())
    report = analyze(patch_pasted(original, tmp_path / "pasted.jpg"), "image/jpeg")
    assert "ELA_REGION_INCONSISTENT" in codes(report)
    assert report.status == "SUSPICIOUS"
    assert kinds(report)["ELA_REGION_INCONSISTENT"] == "EVIDENCE"


def test_a_tiny_image_is_uncertain(tmp_path: Path, base: Image.Image) -> None:
    report = analyze(save(base.resize((120, 200)), tmp_path / "tiny.png"), "image/png")
    assert report.status == "INCONCLUSIVE"
    assert codes(report) == {"ANALYSIS_LIMITED"}


def test_an_undecodable_file_fails(tmp_path: Path) -> None:
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\nnot really a png")
    report = analyze(broken, "image/png")
    assert report.status == "FAILED"


def test_cropping_is_not_claimed(tmp_path: Path, base: Image.Image) -> None:
    # Block-grid crop detection was not reliable on screenshots in tuning and is not used; a
    # crop alone is therefore not a signal (documented limit, D-060).
    lossy = save(base, tmp_path / "c60.jpg", quality=60)
    with Image.open(lossy) as opened:
        cropped = save(
            opened.convert("RGB").crop((3, 5, 1080, 1920)), tmp_path / "crop.jpg", quality=90
        )
    assert "CROPPED_OR_RESAMPLED" not in codes(analyze(cropped, "image/jpeg"))
