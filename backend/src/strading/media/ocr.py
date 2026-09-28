"""EvidenceOCRService: server-side OCR of payment screenshots (owner decision D-060).

**A consistency and risk signal, never proof.** OCR reads what a screenshot shows; it cannot
tell whether money moved. Its values are stored apart from the typed values (``*_OCR_*`` vs
``*_TYPED_*``) and never replace them. It runs only inside the media-processor, after the file
passed authentication, type and size validation, malware scanning, binding and hashing.

* **Engine.** Tesseract (``tesseract`` CLI, TSV output) through ``ToolRunner``: a fixed argument
  list, a local temporary path, no shell, a timeout and resource limits (D-047 item 6). The image
  is first normalized with Pillow (greyscale, dark mode inverted, small images upscaled).
* **Extraction** (pure, testable without Tesseract): the UTR/reference (a labelled token, or a
  12-digit UPI reference), the amount (a currency-marked value, preferring a labelled line), the
  route (UPI or bank keywords; a QR payment is a UPI payment), the provider, the transaction
  date/time text and the payee/beneficiary. Each value carries the confidence of the words it
  came from (0–100). Ambiguous readings get no value, so the matcher sends the order to review.
* The date/time is stored for staff only; nothing compares it (D-058 removed that check).
"""

from __future__ import annotations

import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from strading.media.errors import TransientError
from strading.media.tools import ToolRunner

ENGINE: Final = "tesseract"
# Letters OCR commonly returns for digits inside a numeric reference.
_DIGIT_CONFUSIONS: Final[dict[str, str | int | None]] = {
    "O": "0",
    "I": "1",
    "L": "1",
    "S": "5",
    "B": "8",
}
_MIN_WORDS: Final = 3

_UTR_LABEL = re.compile(
    r"(?:\bUTR\b|\bRRN\b|\bUPI\s*(?:transaction\s*)?(?:Ref(?:erence)?|ID)\b|"
    r"\bRef(?:erence)?\b(?:\s*(?:No\.?|Number|ID))?|"
    r"\bTransaction\s*(?:ID|No\.?|Ref(?:erence)?)\b|\bTxn\s*(?:ID|No\.?)|\bIMPS\s*Ref\b|"
    r"\bBank\s*Ref(?:erence)?(?:\s*No\.?)?)",
    re.IGNORECASE,
)
_TOKEN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ]{4,44}[A-Za-z0-9])")
_RRN = re.compile(r"(?<![0-9])([0-9]{4}\s?[0-9]{4}\s?[0-9]{4})(?![0-9])")
_AMOUNT = re.compile(
    r"(?:₹|\bRs\.?|\bINR|\bRS\.?)\s*"
    r"([0-9]{1,3}(?:,[0-9]{2,3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)(?![0-9])",
    re.IGNORECASE,
)
_BARE_AMOUNT = re.compile(
    r"(?<![0-9.,])([0-9]{1,3}(?:,[0-9]{2,3})*\.[0-9]{2}|[0-9]+\.[0-9]{2})(?![0-9])"
)
_AMOUNT_LABEL = re.compile(
    r"\b(?:paid|amount|received|sent|debited|credited|total|transferred)\b", re.IGNORECASE
)
_UPI_WORDS = re.compile(
    r"\b(?:UPI|BHIM|Google\s*Pay|GPay|PhonePe|Paytm|scan(?:ned)?|QR)\b|@[a-z][a-z0-9.-]+",
    re.IGNORECASE,
)
_BANK_WORDS = re.compile(
    r"\b(?:NEFT|RTGS|IFSC|A/?c(?:count)?\s*(?:No|Number)|Bank\s*Transfer|Net\s*Banking)\b",
    re.IGNORECASE,
)
_PROVIDERS: Final = (
    ("GOOGLE_PAY", re.compile(r"\bGoogle\s*Pay\b|\bGPay\b", re.IGNORECASE)),
    ("PHONEPE", re.compile(r"\bPhonePe\b", re.IGNORECASE)),
    ("PAYTM", re.compile(r"\bPaytm\b", re.IGNORECASE)),
    ("BHIM", re.compile(r"\bBHIM\b", re.IGNORECASE)),
)
_MONTHS = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
_DATETIME = re.compile(
    rf"\b\d{{1,2}}\s+{_MONTHS}\s*,?\s+\d{{4}}(?:\s*,?\s*(?:at\s+)?\d{{1,2}}:\d{{2}}(?::\d{{2}})?\s*(?:[AaPp][Mm])?)?"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp][Mm])?)?",
    re.IGNORECASE,
)
_PAYEE_LABEL = re.compile(
    r"^\s*(?:Paid\s+to|To|Banking\s+name|Beneficiary(?:\s+name)?|Payee)\s*:?\s+(.{2,120})$",
    re.IGNORECASE,
)
_VPA = re.compile(r"\b[a-z0-9][a-z0-9._-]{1,255}@[a-z][a-z0-9.-]{1,63}\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class OcrWord:
    text: str
    conf: int
    block: int
    paragraph: int
    line: int


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    words: tuple[OcrWord, ...]

    def conf_of(self, fragment: str) -> int:
        """The lowest confidence of the words that make up ``fragment``."""
        pieces = [piece for piece in re.split(r"\s+", fragment) if piece]
        matched = [
            word.conf
            for word in self.words
            if any(piece in word.text or word.text in piece for piece in pieces)
        ]
        return min(matched) if matched else min((w.conf for w in self.words), default=0)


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


def parse_tsv(tsv: str) -> list[OcrWord]:
    """Tesseract TSV → words (level 5 rows with text and a confidence)."""
    words: list[OcrWord] = []
    for row in tsv.splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12 or parts[0] != "5":
            continue
        text = parts[11].strip()
        try:
            conf = int(float(parts[10]))
        except ValueError:
            continue
        if not text or conf < 0:
            continue
        words.append(
            OcrWord(text, max(0, min(100, conf)), int(parts[2]), int(parts[3]), int(parts[4]))
        )
    return words


def group_lines(words: list[OcrWord]) -> list[OcrLine]:
    grouped: dict[tuple[int, int, int], list[OcrWord]] = defaultdict(list)
    for word in words:
        grouped[(word.block, word.paragraph, word.line)].append(word)
    return [
        OcrLine(" ".join(w.text for w in line_words), tuple(line_words))
        for _, line_words in sorted(grouped.items())
    ]


def _clean_token(raw: str) -> str | None:
    token = re.sub(r"\s+", "", raw).upper()
    digits = sum(ch.isdigit() for ch in token)
    if digits >= max(6, int(len(token) * 0.7)):
        # Common OCR confusions inside a numeric reference.
        token = token.translate(str.maketrans(_DIGIT_CONFUSIONS))
    if not re.fullmatch(r"[A-Z0-9]{6,35}", token) or digits < 4:
        return None
    return token


def _utr(lines: list[OcrLine]) -> tuple[str | None, int | None]:
    labelled: list[tuple[str, int]] = []
    for index, line in enumerate(lines):
        label = _UTR_LABEL.search(line.text)
        if label is None:
            continue
        rest = line.text[label.end() :].lstrip(" :.#-")
        candidates = [(rest, line)]
        if index + 1 < len(lines):
            candidates.append((lines[index + 1].text, lines[index + 1]))
        for text, source in candidates:
            match = _TOKEN.search(text)
            token = None if match is None else _clean_token(match.group(0))
            if token is not None:
                labelled.append((token, source.conf_of(match.group(0) if match else "")))
                break
    if labelled:
        tokens = {token for token, _ in labelled}
        if len(tokens) > 1:
            return None, None  # contradictory references: leave it to staff
        return labelled[0]
    bare = [
        (_clean_token(m.group(1)), line.conf_of(m.group(1)))
        for line in lines
        for m in _RRN.finditer(line.text)
    ]
    found = {token for token, _ in bare if token is not None}
    if len(found) == 1:
        token, conf = next((t, c) for t, c in bare if t is not None)
        return token, int(conf * 0.8)  # unlabelled: lower confidence
    return None, None


def to_paise(raw: str) -> int | None:
    value = raw.replace(",", "")
    whole, _, fraction = value.partition(".")
    if not whole.isdigit() or (fraction and not fraction.isdigit()):
        return None
    paise = int(whole) * 100 + int(fraction.ljust(2, "0")[:2] or "0")
    return paise if paise > 0 else None


def _amount(lines: list[OcrLine]) -> tuple[int | None, int | None]:
    marked: list[tuple[int, int, bool]] = []
    for line in lines:
        labelled = _AMOUNT_LABEL.search(line.text) is not None
        for match in _AMOUNT.finditer(line.text):
            paise = to_paise(match.group(1))
            if paise is not None:
                marked.append((paise, line.conf_of(match.group(0)), labelled))
        if labelled and not _AMOUNT.search(line.text):
            for match in _BARE_AMOUNT.finditer(line.text):
                paise = to_paise(match.group(1))
                if paise is not None:
                    marked.append((paise, int(line.conf_of(match.group(1)) * 0.8), True))
    if not marked:
        return None, None
    preferred = [m for m in marked if m[2]] or marked
    values = {paise for paise, _, _ in preferred}
    if len(values) > 1:
        return None, None  # several different amounts: leave it to staff
    paise, conf, _ = preferred[0]
    return paise, conf


def _route(text: str, mean: int) -> tuple[str | None, int | None]:
    upi = _UPI_WORDS.search(text) is not None
    bank = _BANK_WORDS.search(text) is not None
    if upi and not bank:
        return "UPI", mean
    if bank and not upi:
        return "BANK", mean
    return None, None


def _payee(lines: list[OcrLine]) -> tuple[str | None, int | None]:
    for line in lines:
        match = _PAYEE_LABEL.match(line.text)
        if match is not None:
            return match.group(1).strip()[:120], line.conf_of(match.group(1))
    for line in lines:
        vpa = _VPA.search(line.text)
        if vpa is not None:
            return vpa.group(0)[:120], line.conf_of(vpa.group(0))
    return None, None


def extract(words: list[OcrWord]) -> OcrExtraction:
    """Payment fields from OCR words. Pure and deterministic."""
    if len(words) < _MIN_WORDS:
        return OcrExtraction(status="UNREADABLE", mean_confidence=None)
    lines = group_lines(words)
    text = "\n".join(line.text for line in lines)
    mean = round(sum(w.conf for w in words) / len(words))
    utr, utr_conf = _utr(lines)
    amount, amount_conf = _amount(lines)
    route, route_conf = _route(text, mean)
    provider = next((name for name, pattern in _PROVIDERS if pattern.search(text)), None)
    datetime_match = _DATETIME.search(text)
    payee, payee_conf = _payee(lines)
    fields = [
        name
        for name, value in (
            ("UTR", utr),
            ("AMOUNT", amount),
            ("ROUTE", route),
            ("PROVIDER", provider),
            ("DATETIME", datetime_match),
            ("PAYEE", payee),
        )
        if value is not None
    ]
    if utr is not None and amount is not None:
        status = "READ"
    elif fields:
        status = "PARTIAL"
    else:
        status = "UNREADABLE"
    return OcrExtraction(
        status=status,
        utr=utr,
        utr_confidence=utr_conf,
        amount_paise=amount,
        amount_confidence=amount_conf,
        route=route,
        route_confidence=route_conf,
        provider=provider,
        datetime_text=None if datetime_match is None else datetime_match.group(0)[:40],
        payee=payee,
        payee_confidence=payee_conf,
        mean_confidence=mean,
        fields=fields,
    )


def prepare_image(path: Path, workdir: Path) -> Path:
    """Greyscale; dark screenshots inverted; small images upscaled for OCR."""
    from PIL import Image, ImageOps  # noqa: PLC0415 - worker-only dependency

    with Image.open(path) as image:
        grey = ImageOps.exif_transpose(image).convert("L")
    histogram = grey.histogram()
    mean = sum(i * count for i, count in enumerate(histogram)) / max(1, sum(histogram))
    if mean < 110:
        grey = ImageOps.invert(grey)
    if min(grey.size) < 1000:
        factor = 2 if min(grey.size) >= 500 else 3
        grey = grey.resize((grey.width * factor, grey.height * factor), Image.Resampling.LANCZOS)
    grey = ImageOps.autocontrast(grey)
    out = Path(tempfile.mkstemp(prefix="ocr-", suffix=".png", dir=workdir)[1])
    grey.save(out, format="PNG")
    return out


class EvidenceOcrService:
    def __init__(self, tools: ToolRunner) -> None:
        self._tools = tools
        self._version: str | None = None

    async def engine_version(self) -> str:
        if self._version is None:
            result = await self._tools.run(ENGINE, "--version")
            first = result.stdout.decode("utf-8", "replace").splitlines()[:1]
            self._version = (first[0].strip() if first else "unknown")[:64]
        return self._version

    async def read(self, path: Path, workdir: Path) -> tuple[str, OcrExtraction]:
        """``(engine_version, extraction)``. A missing engine or a failed run gives status
        ``FAILED`` (the order then goes to staff review), never an exception."""
        try:
            version = await self.engine_version()
            prepared = prepare_image(path, workdir)
            result = await self._tools.run(
                ENGINE, str(prepared), "stdout", "-l", "eng", "--psm", "6", "tsv"
            )
        except (TransientError, OSError, ValueError):
            return "unavailable", OcrExtraction(status="FAILED")
        if result.returncode != 0:
            return version, OcrExtraction(status="FAILED")
        return version, extract(parse_tsv(result.stdout.decode("utf-8", "replace")))
