"""EvidenceOCRService (D-060): TSV parsing and payment-field extraction, and real Tesseract runs
on generated screenshots.

The extraction tests need no OCR engine. The engine tests run wherever ``tesseract`` is
installed (the media image, CI); CI sets ``STRADING_REQUIRE_MEDIA_TOOLS=1`` so they never skip.
OCR values are signals only: nothing here is treated as proof of payment.
"""

from __future__ import annotations

import os
from datetime import date, time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from strading.media.errors import TransientError
from strading.media.ocr import (
    AmountVote,
    EvidenceOcrService,
    OcrWord,
    extract,
    parse_tsv,
    settle_leading_character,
    to_paise,
    vote_amount,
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


def _words(*rows: tuple[str, int, int]) -> list[OcrWord]:
    return [OcrWord(text, 90, 1, 1, i, top, height) for i, (text, top, height) in enumerate(rows)]


def _page(*rows: tuple[str, int, int]) -> tuple[list[OcrWord], int]:
    body = [("Payment", 900, 30), ("received", 950, 30), ("today", 1000, 30)]
    return _words(*rows, *body), 2700


def test_the_passes_agree_on_an_amount_despite_a_misread_rupee_sign() -> None:
    vote = vote_amount([_page(("720", 400, 67)), _page(("%20@", 400, 60)), _page(("720", 400, 67))])
    assert vote.paise == 2000
    assert (vote.confidence or 0) >= 60


def test_a_big_amount_has_no_limit() -> None:
    vote = vote_amount([_page(("%10,00,000", 400, 90)), _page(("~10,00,000", 400, 90))])
    assert vote.paise == 100000000


def _amount_image(path: Path, text: str, *, sign: bool) -> OcrWord:
    """Draws a rupee sign by hand, so the test needs no font that has one."""
    size, gap = 60, 12
    image = Image.new("L", (40 + (len(text) + 1) * (size + gap), 120), 255)
    draw = ImageDraw.Draw(image)
    x = 20
    if sign:
        draw.rectangle((x, 30, x + size - 16, 36), fill=0)
        draw.rectangle((x, 46, x + size - 16, 52), fill=0)
        draw.line((x + 8, 52, x + 34, 90), fill=0, width=7)
    else:
        draw.rectangle((x, 30, x + 36, 90), outline=0, width=7)
    for index in range(len(text) - 1):
        left = x + (index + 1) * (size + gap)
        draw.rectangle((left, 30, left + 36, 90), outline=0, width=7)
    image.save(path)
    return OcrWord(text, 90, 1, 1, 1, 26, 68, 16, image.width - 32)


def test_the_screen_decides_a_leading_digit_never_the_order(tmp_path: Path) -> None:
    path = tmp_path / "amount.png"
    word = _amount_image(path, "21720", sign=True)
    vote = AmountVote(2172000, 172000, 85)
    settled = settle_leading_character(path, [([word], 120)], vote)
    assert settled.paise == 172000
    assert settled.alternative_paise is None


def test_a_real_first_digit_keeps_the_larger_amount(tmp_path: Path) -> None:
    path = tmp_path / "amount.png"
    word = _amount_image(path, "21720", sign=False)
    settled = settle_leading_character(path, [([word], 120)], AmountVote(172000, 2172000, 85))
    assert settled.paise == 2172000


def test_a_dropped_sign_keeps_every_digit_that_was_read(tmp_path: Path) -> None:
    path = tmp_path / "amount.png"
    word = _amount_image(path, "221720", sign=True)  # the sign and five digits on screen
    dropped = OcrWord("21,720", 90, 1, 1, 1, word.top, word.height, word.left, word.width)
    settled = settle_leading_character(path, [([dropped], 120)], AmountVote(172000, 2172000, 85))
    assert settled.paise == 2172000


def test_a_screen_that_does_not_answer_leaves_the_amount_unread(tmp_path: Path) -> None:
    path = tmp_path / "amount.png"
    _amount_image(path, "21720", sign=True)
    other = OcrWord("99,999", 90, 1, 1, 1, 26, 68, 16, 300)
    settled = settle_leading_character(path, [([other], 120)], AmountVote(172000, 2172000, 85))
    assert settled.paise is None
    assert settled.confidence is None


def test_a_comma_rules_out_a_misread_sign() -> None:
    vote = vote_amount([_page(("2,129", 400, 90)), _page(("2,129", 400, 90))])
    assert vote.paise == 212900
    assert vote.alternative_paise is None


def test_adverts_badges_and_banners_do_not_vote() -> None:
    banner = [("11,000", 2300, 150)]
    badge = [("00001", 700, 28)]
    advert = [OcrWord(word, 90, 1, 1, 50, 500, 30) for word in ("@100", "=", "%1")]
    words, height = _page(*banner, *badge)
    vote = vote_amount([(words + advert, height), (words + advert, height)])
    assert vote.paise is None


def test_one_pass_alone_is_not_enough() -> None:
    assert vote_amount([_page(("%500", 400, 60)), _page()]).paise is None


def test_a_reference_with_a_copy_word_or_icon_beside_it_is_read() -> None:
    for line, reference in (
        ("UPI Ref No: 663800955863 Copy", "663800955863"),
        ("UTR: 630452088651 a)", "630452088651"),
        ("Bank reference ID 665570943381 |U", "665570943381"),
    ):
        words = [OcrWord(word, 90, 1, 1, 1) for word in line.split()]
        words += [OcrWord("Payment", 90, 1, 1, 2), OcrWord("received", 90, 1, 1, 2)]
        assert extract(words).utr == reference


def test_the_short_year_date_is_read() -> None:
    words = [OcrWord(word, 90, 1, 1, 1) for word in ["26", "Oct", "'26", "at", "5:23PM"]]
    words += [OcrWord("Payment", 90, 1, 1, 2), OcrWord("received", 90, 1, 1, 2)]
    result = extract(words)
    assert result.txn_date == date(2026, 10, 26)
    assert result.txn_time == time(17, 23)
