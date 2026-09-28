"""EvidenceOCRService (D-060): TSV parsing and payment-field extraction, and real Tesseract runs
on generated screenshots.

The extraction tests need no OCR engine. The engine tests run wherever ``tesseract`` is
installed (the media image, CI); CI sets ``STRADING_REQUIRE_MEDIA_TOOLS=1`` so they never skip.
OCR values are signals only: nothing here is treated as proof of payment.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from strading.media.errors import TransientError
from strading.media.ocr import (
    EvidenceOcrService,
    OcrWord,
    extract,
    parse_tsv,
    to_paise,
)
from strading.media.tools import ToolRunner

REQUIRE_TOOLS = os.environ.get("STRADING_REQUIRE_MEDIA_TOOLS") == "1"
HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)


def tsv(lines: list[list[tuple[str, int]]]) -> str:
    rows = [HEADER]
    for line_no, words in enumerate(lines, start=1):
        rows.append(f"4\t1\t1\t1\t{line_no}\t0\t0\t0\t0\t0\t-1\t")
        for word_no, (text, conf) in enumerate(words, start=1):
            rows.append(f"5\t1\t1\t1\t{line_no}\t{word_no}\t0\t0\t10\t10\t{conf}\t{text}")
    return "\n".join(rows)


def words(*lines: str, conf: int = 92) -> list[OcrWord]:
    return parse_tsv(tsv([[(w, conf) for w in line.split()] for line in lines]))


def test_tsv_parsing_skips_non_words_and_bad_rows() -> None:
    parsed = parse_tsv(tsv([[("Paid", 95), ("to", 91)], [("", 50), ("x", -1)]]) + "\n5\tbad")
    assert [(w.text, w.conf) for w in parsed] == [("Paid", 95), ("to", 91)]


def test_a_typical_upi_screenshot() -> None:
    result = extract(
        words(
            "Google Pay",
            "Paid to Rahul Sharma",
            "rahul.sharma@okaxis",
            "₹2,129.00",
            "Completed",
            "12 Sept 2026, 10:42 am",
            "UPI transaction ID",
            "412345678901",
        )
    )
    assert result.status == "READ"
    assert result.utr == "412345678901"
    assert result.amount_paise == 212_900
    assert result.route == "UPI"
    assert result.provider == "GOOGLE_PAY"
    assert result.payee == "Rahul Sharma"
    assert result.datetime_text is not None
    assert result.datetime_text.startswith("12 Sept 2026")
    assert result.utr_confidence == 92
    assert set(result.fields) >= {"UTR", "AMOUNT", "ROUTE", "PROVIDER", "PAYEE", "DATETIME"}


def test_a_bank_transfer_screenshot() -> None:
    result = extract(
        words(
            "IMPS Transfer Successful",
            "Amount debited Rs. 1500.00",
            "Beneficiary: Anita Traders",
            "A/c No XXXXXX4321 IFSC HDFC0001234",
            "Ref No: 123456789012",
        )
    )
    assert result.utr == "123456789012"
    assert result.amount_paise == 150_000
    assert result.route == "BANK"


def test_common_digit_confusions_are_corrected_in_numeric_references() -> None:
    result = extract(words("Paid ₹500.00", "UTR: 4I23456789O1", "UPI"))
    assert result.utr == "412345678901"


def test_contradictory_amounts_or_references_give_no_value() -> None:
    amounts = extract(words("Paid ₹500.00", "Amount ₹550.00", "UTR 412345678901"))
    assert amounts.amount_paise is None
    references = extract(words("UTR 412345678901", "Ref No 499999999999", "Paid ₹500"))
    assert references.utr is None


def test_an_unlabelled_rrn_gets_a_lower_confidence() -> None:
    result = extract(words("Payment successful", "₹500.00", "412345678901", conf=90))
    assert result.utr == "412345678901"
    assert result.utr_confidence == 72  # 0.8 of the word confidence


def test_mixed_route_keywords_are_ambiguous() -> None:
    result = extract(words("UPI", "NEFT reference 412345678901", "₹500.00 paid"))
    assert result.route is None


def test_too_little_text_is_unreadable() -> None:
    assert extract(words("hello")).status == "UNREADABLE"
    assert extract([]).status == "UNREADABLE"
    assert extract(words("some random words here", "nothing useful")).status == "UNREADABLE"


def test_low_confidence_is_reported() -> None:
    result = extract(words("Paid ₹500.00", "UTR 412345678901", "UPI", conf=35))
    assert result.utr_confidence == 35
    assert result.amount_confidence == 35


def test_to_paise_is_exact() -> None:
    assert to_paise("2,129.00") == 212_900
    assert to_paise("2129.5") == 212_950
    assert to_paise("1,00,000") == 10_000_000
    assert to_paise("0.00") is None
    assert to_paise("12a") is None


# ---- the real engine ----------------------------------------------------------------------
def _screenshot(path: Path, lines: list[str], *, dark: bool = False, size: int = 34) -> Path:
    font = ImageFont.load_default(size=size)
    image = Image.new(
        "RGB", (1080, 180 + 90 * len(lines)), (18, 18, 18) if dark else (255, 255, 255)
    )
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text(
            (80, 90 + 90 * index), line, fill=(235, 235, 235) if dark else (20, 20, 20), font=font
        )
    image.save(path, format="PNG")
    return path


@pytest.fixture
def ocr_service() -> EvidenceOcrService:
    if not ToolRunner.available("tesseract"):
        if REQUIRE_TOOLS:
            pytest.fail("tesseract is required (STRADING_REQUIRE_MEDIA_TOOLS=1).")
        pytest.skip("tesseract is not installed on this host (runs in CI and the media image)")
    return EvidenceOcrService(ToolRunner(timeout_seconds=60))


@pytest.mark.anyio
@pytest.mark.parametrize("dark", [False, True])
async def test_tesseract_reads_a_generated_screenshot(
    tmp_path: Path, ocr_service: EvidenceOcrService, dark: bool
) -> None:
    image = _screenshot(
        tmp_path / "shot.png",
        ["UPI payment", "Paid to Rahul Sharma", "Rs. 2,129.00", "UTR: 412345678901"],
        dark=dark,
    )
    version, result = await ocr_service.read(image, tmp_path)
    assert version.startswith("tesseract")
    assert result.utr == "412345678901"
    assert result.amount_paise == 212_900
    assert result.route == "UPI"
    assert (result.utr_confidence or 0) >= 60


@pytest.mark.anyio
async def test_tesseract_on_a_blank_image_is_unreadable(
    tmp_path: Path, ocr_service: EvidenceOcrService
) -> None:
    image = _screenshot(tmp_path / "blank.png", [])
    _, result = await ocr_service.read(image, tmp_path)
    assert result.status == "UNREADABLE"
    assert result.utr is None
    assert result.amount_paise is None


@pytest.mark.anyio
async def test_a_missing_engine_fails_softly(tmp_path: Path) -> None:
    class NoTools(ToolRunner):
        async def run(self, name: str, *args: str) -> object:  # type: ignore[override]
            raise TransientError(f"{name} is not installed")

    image = _screenshot(tmp_path / "shot.png", ["UTR 412345678901"])
    version, result = await EvidenceOcrService(NoTools(timeout_seconds=5)).read(image, tmp_path)
    assert (version, result.status) == ("unavailable", "FAILED")  # the order goes to staff
