"""EvidenceOCRService: server-side OCR of payment screenshots (owner decisions D-060, 2026-11-22).

**A consistency and risk signal, never proof.** OCR reads what a screenshot shows; it cannot
tell whether money moved. Its values are stored apart from the typed values (``*_OCR_*`` vs
``*_TYPED_*``) and never replace them. It runs only inside the media-processor, after the file
passed authentication, type and size validation, malware scanning, binding and hashing.

* **Engine.** PaddleOCR **PP-OCRv6 Medium** (text detection ``PP-OCRv6_medium_det``, recognition
  ``PP-OCRv6_medium_rec``; owner, 2026-11-22, replacing Tesseract). The models are named
  explicitly and loaded from the directory baked into the media image; a directory holding any
  other model is refused, so no other model is ever substituted. The image is decoded and
  normalized by Pillow (orientation, RGB, bounded size) and handed to the engine as pixels, so
  the engine never parses the uploaded file itself.
* **Extraction.** ``strading.media.upi_receipt``: deterministic UPI receipt fields over the
  engine's lines, boxes and scores (direction, parties, amount, UTR, date and time, provider,
  status). A field read in two different ways gets no value.
* **Failure.** A missing engine, a failed start, a timeout or an unreadable result gives status
  ``FAILED`` or ``UNREADABLE``: the order then goes to staff review, never to approval.
* **Interface.** ``OcrEngine`` is what a later fallback provider would implement; none exists.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path
from typing import Any, Final, Protocol

from strading.media.tools import ToolRunner
from strading.media.upi_receipt import Party, TextLine, UpiReceipt, read_receipt

ENGINE: Final = "pp-ocrv6-medium"
DETECTION_MODEL: Final = "PP-OCRv6_medium_det"
RECOGNITION_MODEL: Final = "PP-OCRv6_medium_rec"
# Where the media image keeps the two model directories (``<dir>/<model name>``).
MODEL_DIR_ENV: Final = "STRADING_OCR_MODEL_DIR"
DEFAULT_MODEL_DIR: Final = "/app/ocr-models"
TIMEOUT_SECONDS: Final = 180.0
_MAX_SIDE: Final = 4096  # larger screenshots are scaled down before recognition


@dataclass(frozen=True, slots=True)
class PartyReading:
    """One side of the transfer as the screenshot shows it (any part may be missing)."""

    name: str | None = None
    name_confidence: int | None = None
    vpa: str | None = None
    account_last4: str | None = None
    ifsc: str | None = None
    identifier_confidence: int | None = None


@dataclass(frozen=True, slots=True)
class OcrExtraction:
    status: str  # READ, PARTIAL, UNREADABLE, FAILED
    utr: str | None = None
    utr_confidence: int | None = None
    amount_paise: int | None = None
    amount_confidence: int | None = None
    route: str | None = None
    route_confidence: int | None = None
    provider: str | None = None
    datetime_text: str | None = None
    payee: str | None = None
    payee_confidence: int | None = None
    mean_confidence: int | None = None
    fields: list[str] = field(default_factory=list)
    txn_date: date | None = None
    txn_time: time | None = None
    datetime_confidence: int | None = None
    payer: PartyReading | None = None
    payee_party: PartyReading | None = None
    transaction_status: str | None = None  # SUCCESS, FAILED, PENDING
    transaction_status_confidence: int | None = None


class OcrEngine(Protocol):
    """A text engine: lines with boxes and scores for one image."""

    async def version(self) -> str: ...

    async def recognise(self, path: Path, workdir: Path) -> tuple[list[TextLine], int, int]:
        """``(lines, width, height)`` of the image at ``path``."""
        ...


class ModelMismatchError(RuntimeError):
    """A model directory holds a different model than the one required."""


# The exact PP-OCRv6 Medium files (official release, verified 2026-11-22). The media image bakes
# them in at build time; a directory with any other file content is refused.
MODEL_SHA256: Final[dict[str, dict[str, str]]] = {
    DETECTION_MODEL: {
        "inference.pdiparams": "85218d2e3d98f5a21c58b4220627be923a97aee5db3cc71f39536ab31ac53960",
        "inference.json": "0f1a7ec35da36173529c7a60238b7f7919e3831929c3f700ad90ad4896adecd5",
        "inference.yml": "7298d5ead546584af2504d03355f881ac7a7bc0eb1e282d3e159277c1d0af871",
    },
    RECOGNITION_MODEL: {
        "inference.pdiparams": "1b01c79a914587933f615569e75de54f2e638ebb5d3f3b3c1b38c24ede8c7319",
        "inference.json": "0b2e25e990bd072f1bf77d59d67d508bce6c4bd44af6624e0fb27d6da2cd00e8",
        "inference.yml": "991b700facf5b50a7de193468207d5f4255b538dde0d312ae3b7c7a9b6873129",
    },
}


def verify_model_dir(directory: Path, model: str) -> None:
    """Refuse a directory that is not exactly the pinned ``model``."""
    import hashlib  # noqa: PLC0415

    config = directory / "inference.yml"
    if not config.is_file() or f"model_name: {model}" not in config.read_text("utf-8"):
        raise ModelMismatchError(f"{directory} does not hold {model}")
    for name, expected in MODEL_SHA256[model].items():
        path = directory / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        if digest != expected:
            raise ModelMismatchError(f"{path} is not the pinned {model} file")


def _model_dirs() -> tuple[Path, Path] | None:
    """The baked model directories. Where ``STRADING_OCR_MODEL_DIR`` is set (the media image)
    they must exist and match the pins; without it (development, CI) the named models are
    fetched by PaddleOCR itself."""
    configured = os.environ.get(MODEL_DIR_ENV)
    base = Path(configured or DEFAULT_MODEL_DIR)
    det, rec = base / DETECTION_MODEL, base / RECOGNITION_MODEL
    if not (det.is_dir() and rec.is_dir()):
        if configured:
            raise ModelMismatchError(f"{base} does not hold the PP-OCRv6 Medium models")
        return None
    verify_model_dir(det, DETECTION_MODEL)
    verify_model_dir(rec, RECOGNITION_MODEL)
    return det, rec


def _normalized_pixels(path: Path) -> tuple[Any, int, int]:
    """Decoded by Pillow (never by the engine): orientation applied, RGB, bounded size; BGR."""
    import numpy as np  # noqa: PLC0415 - worker-only dependency
    from PIL import Image, ImageOps  # noqa: PLC0415 - worker-only dependency

    with Image.open(path) as image:
        rgb = ImageOps.exif_transpose(image).convert("RGB")
    if max(rgb.size) > _MAX_SIDE:
        rgb.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
    pixels = np.asarray(rgb)[:, :, ::-1].copy()  # the engine expects BGR
    return pixels, rgb.width, rgb.height


class PaddleOcrEngine:
    """PP-OCRv6 Medium in-process, loaded once, one image at a time."""

    _lock = threading.Lock()
    _pipeline: Any = None

    async def version(self) -> str:
        from importlib.metadata import version  # noqa: PLC0415

        return f"PP-OCRv6_medium paddleocr {version('paddleocr')} paddle {version('paddlepaddle')}"[
            :64
        ]

    @classmethod
    def _load(cls) -> Any:
        if cls._pipeline is None:
            from paddleocr import PaddleOCR  # noqa: PLC0415 - worker-only dependency

            options: dict[str, Any] = {
                "text_detection_model_name": DETECTION_MODEL,
                "text_recognition_model_name": RECOGNITION_MODEL,
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
                # PaddlePaddle 3.3's oneDNN path fails on CPU for these models (PIR attribute
                # error); the model and its weights are the same either way.
                "enable_mkldnn": False,
            }
            dirs = _model_dirs()
            if dirs is not None:
                options["text_detection_model_dir"] = str(dirs[0])
                options["text_recognition_model_dir"] = str(dirs[1])
            cls._pipeline = PaddleOCR(**options)
        return cls._pipeline

    def _recognise_sync(self, path: Path) -> tuple[list[TextLine], int, int]:
        pixels, width, height = _normalized_pixels(path)
        with self._lock:
            result = self._load().predict(pixels)[0]
        data = result.json.get("res", result.json)
        lines = [
            TextLine(str(text), float(score), int(box[0]), int(box[1]), int(box[2]), int(box[3]))
            for text, score, box in zip(
                data.get("rec_texts") or [],
                data.get("rec_scores") or [],
                data.get("rec_boxes") or [],
                strict=True,
            )
        ]
        return lines, width, height

    async def recognise(self, path: Path, workdir: Path) -> tuple[list[TextLine], int, int]:
        del workdir  # nothing is written: the pixels go to the engine in memory
        return await asyncio.to_thread(self._recognise_sync, path)


def _party(party: Party) -> PartyReading | None:
    if (
        party.name is None
        and party.vpa is None
        and party.account_last4 is None
        and party.ifsc is None
    ):
        return None
    return PartyReading(
        name=party.name,
        name_confidence=party.name_confidence,
        vpa=party.vpa,  # a full UPI ID only, never a masked one
        account_last4=party.account_last4,
        ifsc=party.ifsc,
        identifier_confidence=party.identifier_confidence,
    )


def to_extraction(receipt: UpiReceipt) -> OcrExtraction:
    """The stored OCR fields (unchanged shape) from a UPI receipt reading."""
    payee_text = receipt.payee.name or receipt.payee.vpa
    payee_conf = (
        receipt.payee.name_confidence if receipt.payee.name else receipt.payee.identifier_confidence
    )
    payer_party, payee_party = _party(receipt.payer), _party(receipt.payee)
    fields = [
        name
        for name, value in (
            ("UTR", receipt.utr),
            ("AMOUNT", receipt.amount_paise),
            ("ROUTE", receipt.route),
            ("PROVIDER", receipt.provider),
            ("DATETIME", receipt.datetime_text),
            ("PAYEE", payee_text),
            ("TXN_DATE", receipt.txn_date),
            ("TXN_TIME", receipt.txn_time),
            ("PAYER_PARTY", payer_party),
            ("PAYEE_PARTY", payee_party),
            ("TXN_STATUS", receipt.status),
        )
        if value is not None
    ]
    if receipt.utr is not None and receipt.amount_paise is not None:
        status = "READ"
    elif fields:
        status = "PARTIAL"
    else:
        status = "UNREADABLE"
    return OcrExtraction(
        status=status,
        utr=receipt.utr,
        utr_confidence=receipt.utr_confidence,
        amount_paise=receipt.amount_paise,
        amount_confidence=receipt.amount_confidence,
        route=receipt.route,
        route_confidence=receipt.mean_confidence if receipt.route else None,
        provider=receipt.provider,
        datetime_text=receipt.datetime_text,
        payee=None if payee_text is None else payee_text[:120],
        payee_confidence=payee_conf if payee_text else None,
        mean_confidence=receipt.mean_confidence,
        fields=fields,
        txn_date=receipt.txn_date,
        txn_time=receipt.txn_time,
        datetime_confidence=receipt.datetime_confidence if receipt.txn_date else None,
        payer=payer_party,
        payee_party=payee_party,
        transaction_status=receipt.status,
        transaction_status_confidence=receipt.status_confidence,
    )


class EvidenceOcrService:
    def __init__(self, tools: ToolRunner | None = None, engine: OcrEngine | None = None) -> None:
        del tools  # the engine runs in-process; kept for the processor's call signature
        self._engine: OcrEngine = engine or PaddleOcrEngine()
        self._version: str | None = None

    async def engine_version(self) -> str:
        if self._version is None:
            self._version = (await self._engine.version())[:64]
        return self._version

    async def read(self, path: Path, workdir: Path) -> tuple[str, OcrExtraction]:
        """``(engine_version, extraction)``. A missing engine or a failed run gives status
        ``FAILED`` (the order then goes to staff review), never an exception."""
        try:
            version = await self.engine_version()
            async with asyncio.timeout(TIMEOUT_SECONDS):
                lines, width, height = await self._engine.recognise(path, workdir)
        except Exception:  # noqa: BLE001 - any engine failure means "not read", never approval
            return "unavailable", OcrExtraction(status="FAILED")
        return version, to_extraction(read_receipt(lines, width, height))
