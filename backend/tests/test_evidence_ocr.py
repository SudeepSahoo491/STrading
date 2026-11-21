"""EvidenceOCRService (D-060; PP-OCRv6 Medium, owner 2026-11-22): UPI receipt extraction and real
engine runs on generated screenshots.

The extraction tests need no OCR engine: they feed synthetic engine lines (text, score, box). The
engine tests run wherever PaddleOCR and the PP-OCRv6 Medium models are installed (the media
image); ``STRADING_REQUIRE_MEDIA_TOOLS=1`` makes them fail instead of skipping. No real payment
screenshot or personal data is used here (the owner's reference set stays outside the repository,
``strading.tools.ocr_reference_eval``). OCR values are signals only, never proof of payment.
"""

from __future__ import annotations

import importlib.util
import os
from datetime import date, time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from strading.media.ocr import (
    MODEL_DIR_ENV,
    EvidenceOcrService,
    ModelMismatchError,
    OcrExtraction,
    _model_dirs,
    to_extraction,
)
from strading.media.upi_receipt import TextLine, _to_paise, read_receipt

REQUIRE_TOOLS = os.environ.get("STRADING_REQUIRE_MEDIA_TOOLS") == "1"
WIDTH, HEIGHT = 600, 1400


def lines(*texts: str, conf: int = 92, tall: dict[int, int] | None = None) -> list[TextLine]:
    """Engine lines stacked down the left of a phone-sized screen; ``tall`` sets heights."""
    out = []
    for n, text in enumerate(texts):
        height = (tall or {}).get(n, 30)
        top = 120 + 70 * n
        out.append(TextLine(text, conf / 100, 20, top, 20 + 14 * len(text), top + height))
    return out


def extract(engine_lines: list[TextLine]) -> OcrExtraction:
    return to_extraction(read_receipt(engine_lines, WIDTH, HEIGHT))


def test_a_typical_upi_screenshot() -> None:
    result = extract(
        lines(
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
        lines(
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


def test_letters_inside_a_reference_are_never_corrected() -> None:
    """Owner, 2026-11-22: an uncertain number is never silently corrected (no I->1, O->0)."""
    result = extract(lines("Paid ₹500.00", "UTR: 4I23456789O1", "UPI"))
    assert result.utr is None


def test_contradictory_amounts_or_references_give_no_value() -> None:
    amounts = extract(lines("Paid ₹500.00", "Amount ₹550.00", "UTR 412345678901"))
    assert amounts.amount_paise is None
    references = extract(lines("UTR 412345678901", "Ref No 499999999999", "Paid ₹500"))
    assert references.utr is None


def test_an_unlabelled_rrn_gets_a_lower_confidence() -> None:
    result = extract(lines("Payment successful", "₹500.00", "412345678901", conf=90))
    assert result.utr == "412345678901"
    assert result.utr_confidence == 72  # 0.8 of the line's confidence


def test_mixed_route_keywords_are_ambiguous() -> None:
    result = extract(lines("UPI", "NEFT reference 412345678901", "₹500.00 paid"))
    assert result.route is None


def test_too_little_text_is_unreadable() -> None:
    assert extract(lines("hello")).status == "UNREADABLE"
    assert extract([]).status == "UNREADABLE"
    assert extract(lines("some random words here", "nothing useful")).status == "UNREADABLE"


def test_low_confidence_is_reported() -> None:
    result = extract(lines("Paid ₹500.00", "UTR 412345678901", "UPI", conf=35))
    assert result.utr_confidence == 35
    assert result.amount_confidence == 35


def test_to_paise_is_exact() -> None:
    assert _to_paise("2,129.00") == 212_900
    assert _to_paise("2129.5") == 212_950
    assert _to_paise("1,00,000") == 10_000_000
    assert _to_paise("0.00") is None
    assert _to_paise("12a") is None


def test_a_reference_with_a_copy_word_or_icon_beside_it_is_read() -> None:
    for line, reference in (
        ("UPI Ref No: 663800955863 Copy", "663800955863"),
        ("UTR: 630452088651 a)", "630452088651"),
        ("Bank reference ID 665570943381 |U", "665570943381"),
    ):
        assert extract(lines(line, "Payment received", "₹10")).utr == reference


def test_an_app_order_id_is_never_the_utr() -> None:
    result = extract(
        lines(
            "MobiKwik Order ID",
            "ORD987654321ABCDEFGHJKMNPQR",
            "UPI Transaction ID",
            "512345678901",
        )
    )
    assert result.utr == "512345678901"
    long_id = extract(lines("PhonePe Transaction ID", "T9900112233445566778899", "Received from"))
    assert long_id.utr is None


def test_the_short_year_date_is_read() -> None:
    result = extract(lines("Payment received", "26 Oct '26 at 5:23PM", "₹10"))
    assert result.txn_date == date(2026, 10, 26)
    assert result.txn_time == time(17, 23)


def test_a_date_without_a_year_keeps_no_date() -> None:
    receipt = read_receipt(
        lines("Payment Received", "₹25", "November 22 at 12:14 AM"), WIDTH, HEIGHT
    )
    assert receipt.txn_date is None  # never invented
    assert receipt.month_day == (11, 22)
    assert receipt.txn_time == time(0, 14)


def test_the_status_bar_clock_is_never_the_transaction_time() -> None:
    status_bar = TextLine("11:12", 1.0, 20, 14, 70, 39)  # the phone's clock, top of the screen
    body = lines("Received", "₹21", "21 Nov 2026, 11:11 PM")
    receipt = read_receipt([status_bar, *body], WIDTH, HEIGHT)
    assert receipt.txn_time == time(23, 11)


# ---- amounts: dropped or misread rupee sign, adverts, balances ---------------------------------


def test_a_hero_number_without_its_rupee_sign_is_the_amount() -> None:
    receipt = read_receipt(
        lines(
            "To Rahul Sharma",
            "200",
            "Completed",
            "UPI transaction ID",
            "512345678901",
            tall={1: 77},
        ),
        WIDTH,
        HEIGHT,
    )
    assert receipt.amount_paise == 20_000


def test_a_misread_rupee_sign_before_a_hero_number() -> None:
    receipt = read_receipt(
        lines("Payment received", "マ11", "UPI txn ID : 512345678901", tall={1: 111}), WIDTH, HEIGHT
    )
    assert receipt.amount_paise == 1_100


def test_a_small_plain_number_is_never_the_amount() -> None:
    receipt = read_receipt(
        lines("Payment received", "11", "UPI txn ID : 512345678901"), WIDTH, HEIGHT
    )
    assert receipt.amount_paise is None


@pytest.mark.parametrize(
    "advert",
    ["Get up to ₹1Lakh credit on UPI", "Pay upto ₹500 without PIN via", "Closing Balance: ₹2.98"],
)
def test_offers_and_balances_never_count(advert: str) -> None:
    receipt = read_receipt(
        lines("Money Received", "₹1", advert, "UPI Ref No: 512345678901"), WIDTH, HEIGHT
    )
    assert receipt.amount_paise == 100


def test_an_offer_amount_under_its_words_never_counts() -> None:
    """As PhonePe prints it: the offer's words, then its figure right under them."""
    receipt = read_receipt(
        [
            *lines("Paid to", "Rahul Sharma ₹101", "UTR: 512345678901"),
            TextLine("Enjoy seamless and safer payments up to", 1.0, 42, 1017, 400, 1037),
            TextLine("₹10,000.", 0.92, 39, 1038, 120, 1060),
        ],
        WIDTH,
        HEIGHT,
    )
    assert receipt.amount_paise == 10_100


def test_the_amount_in_words_must_agree() -> None:
    agree = read_receipt(
        lines("Sent Successfully", "₹200", "Rupees Two Hundred Only"), WIDTH, HEIGHT
    )
    assert agree.amount_paise == 20_000
    disagree = read_receipt(
        lines("Sent Successfully", "₹250", "Rupees Two Hundred Only"), WIDTH, HEIGHT
    )
    assert disagree.amount_paise is None
    assert "AMOUNT" in disagree.ambiguities


# ---- direction and parties ---------------------------------------------------------------------


def test_a_senders_and_a_receivers_screen() -> None:
    sent = read_receipt(
        lines("Paid successfully", "₹20", "Paid to", "Rahul Sharma", "rahul@okaxis"), WIDTH, HEIGHT
    )
    assert (sent.direction, sent.payee.name, sent.payee.vpa) == (
        "SENT",
        "Rahul Sharma",
        "rahul@okaxis",
    )
    received = read_receipt(
        lines("Received", "₹20", "Received from", "Amit Verma", "amit@ybl"), WIDTH, HEIGHT
    )
    assert (received.direction, received.payer.name, received.payer.vpa) == (
        "RECEIVED",
        "Amit Verma",
        "amit@ybl",
    )


def test_the_other_sides_app_is_never_a_direction_or_provider_cue() -> None:
    receipt = read_receipt(
        lines(
            "From Amit Verma",
            "200",
            "Sent using Paytm UPI",
            "Completed",
            "Google transaction ID",
            tall={1: 77},
        ),
        WIDTH,
        HEIGHT,
    )
    assert (
        receipt.direction == "RECEIVED"
    )  # Google Pay's "From …" heading; "Sent using" names the payer's app
    assert receipt.provider == "GOOGLE_PAY"
    assert receipt.payer.name == "Amit Verma"


@pytest.mark.parametrize(
    ("shown", "tail"),
    [
        ("******1234@mbk", "1234@mbk"),
        ("..ab12@okaxis on Google Pay", "ab12@okaxis"),
        ("xxxxxx5678@superyes", "5678@superyes"),
    ],
)
def test_a_masked_upi_id_is_never_a_full_one(shown: str, tail: str) -> None:
    receipt = read_receipt(
        lines("Payment received", "₹10", "Received from", "Amit Verma", shown), WIDTH, HEIGHT
    )
    assert receipt.payer.vpa is None
    assert receipt.payer.vpa_masked_tail == tail
    assert to_extraction(receipt).payer is not None
    assert to_extraction(receipt).payer.vpa is None  # type: ignore[union-attr]


def test_two_different_names_for_one_side_give_no_name() -> None:
    receipt = read_receipt(
        lines("Paid ₹10", "Paid to", "Rahul Sharma", "To: Priya Nair", "UTR 512345678901"),
        WIDTH,
        HEIGHT,
    )
    assert receipt.payee.name is None
    assert "PAYEE_NAME" in receipt.ambiguities


def test_the_same_name_with_and_without_its_space_is_one_name() -> None:
    receipt = read_receipt(
        lines("From AMIT VERMA", "101", "Completed", "From: AMITVERMA", tall={1: 100}),
        WIDTH,
        HEIGHT,
    )
    assert receipt.payer.name == "AMIT VERMA"


def test_a_two_column_card_names_payer_then_payee() -> None:
    card = [
        TextLine("FREECHARGE", 0.95, 260, 130, 360, 147),
        TextLine("Amit", 1.0, 50, 260, 110, 286),
        TextLine("Rahul Sharma", 1.0, 350, 262, 480, 283),
        TextLine("XXXXXX5678@superyes", 0.96, 350, 298, 500, 316),
        TextLine("Money sent successfully!", 1.0, 190, 510, 420, 531),
        TextLine("₹25", 0.91, 250, 547, 350, 604),
    ]
    receipt = read_receipt(card, 610, 1356)
    assert (receipt.provider, receipt.direction) == ("FREECHARGE", "SENT")
    assert (receipt.payer.name, receipt.payee.name) == ("Amit", "Rahul Sharma")
    assert receipt.payee.vpa_masked_tail == "5678@superyes"


# ---- the real engine (media image) -------------------------------------------------------------


def _screenshot(path: Path, texts: list[str], *, size: int = 34) -> Path:
    font = ImageFont.load_default(size=size)
    image = Image.new("RGB", (1080, 180 + 90 * len(texts)), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for index, text in enumerate(texts):
        draw.text((80, 90 + 90 * index), text, fill=(20, 20, 20), font=font)
    image.save(path, format="PNG")
    return path


@pytest.fixture
def ocr_service() -> EvidenceOcrService:
    if importlib.util.find_spec("paddleocr") is None:
        if REQUIRE_TOOLS:
            pytest.fail("PaddleOCR is required (STRADING_REQUIRE_MEDIA_TOOLS=1).")
        pytest.skip("PaddleOCR is not installed on this host (runs in the media image)")
    return EvidenceOcrService()


@pytest.mark.anyio
async def test_pp_ocrv6_reads_a_generated_screenshot(
    tmp_path: Path, ocr_service: EvidenceOcrService
) -> None:
    image = _screenshot(
        tmp_path / "shot.png",
        ["UPI payment", "Paid to Rahul Sharma", "Rs. 2,129.00", "UTR: 412345678901"],
    )
    version, result = await ocr_service.read(image, tmp_path)
    assert version.startswith("PP-OCRv6_medium")
    assert result.utr == "412345678901"
    assert result.amount_paise == 212_900
    assert result.route == "UPI"
    assert (result.utr_confidence or 0) >= 60


@pytest.mark.anyio
async def test_pp_ocrv6_on_a_blank_image_is_unreadable(
    tmp_path: Path, ocr_service: EvidenceOcrService
) -> None:
    image = _screenshot(tmp_path / "blank.png", [])
    _, result = await ocr_service.read(image, tmp_path)
    assert result.status == "UNREADABLE"
    assert result.utr is None
    assert result.amount_paise is None


@pytest.mark.anyio
async def test_a_failing_engine_fails_softly(tmp_path: Path) -> None:
    class BrokenEngine:
        async def version(self) -> str:
            return "broken"

        async def recognise(self, path: Path, workdir: Path) -> tuple[list[TextLine], int, int]:
            raise RuntimeError("the engine could not start")

    image = _screenshot(tmp_path / "shot.png", ["UTR 412345678901"])
    version, result = await EvidenceOcrService(engine=BrokenEngine()).read(image, tmp_path)
    assert (version, result.status) == ("unavailable", "FAILED")  # the order goes to staff


@pytest.mark.anyio
async def test_a_missing_engine_fails_softly(tmp_path: Path) -> None:
    class MissingEngine:
        async def version(self) -> str:
            raise ImportError("No module named 'paddleocr'")

        async def recognise(self, path: Path, workdir: Path) -> tuple[list[TextLine], int, int]:
            raise AssertionError("never reached")

    image = _screenshot(tmp_path / "shot.png", ["UTR 412345678901"])
    version, result = await EvidenceOcrService(engine=MissingEngine()).read(image, tmp_path)
    assert (version, result.status) == ("unavailable", "FAILED")


def test_a_model_directory_with_another_model_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, declared in (
        ("PP-OCRv6_medium_det", "PP-OCRv6_medium_det"),
        ("PP-OCRv6_medium_rec", "PP-OCRv5_server_rec"),
    ):
        (tmp_path / name).mkdir()
        (tmp_path / name / "inference.yml").write_text(
            f"Global:\n  model_name: {declared}\n", "utf-8"
        )
    monkeypatch.setenv(MODEL_DIR_ENV, str(tmp_path))
    with pytest.raises(ModelMismatchError):
        _model_dirs()


def test_a_configured_model_directory_must_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The media image sets the directory: a missing one fails closed, never downloads."""
    monkeypatch.setenv(MODEL_DIR_ENV, str(tmp_path / "absent"))
    with pytest.raises(ModelMismatchError):
        _model_dirs()


def test_a_model_file_that_differs_from_the_pin_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "inference.yml").write_text(f"Global:\n  model_name: {name}\n", "utf-8")
        (tmp_path / name / "inference.pdiparams").write_bytes(b"not the weights")
    monkeypatch.setenv(MODEL_DIR_ENV, str(tmp_path))
    with pytest.raises(ModelMismatchError):
        _model_dirs()


def test_without_configuration_the_named_models_are_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MODEL_DIR_ENV, raising=False)
    if Path("/app/ocr-models").exists():
        pytest.skip("the media image has its baked models")
    assert _model_dirs() is None
