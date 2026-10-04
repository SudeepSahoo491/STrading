"""EvidenceOCRService: server-side OCR of payment screenshots (owner decision D-060).

**A consistency and risk signal, never proof.** OCR reads what a screenshot shows; it cannot
tell whether money moved. Its values are stored apart from the typed values (``*_OCR_*`` vs
``*_TYPED_*``) and never replace them. It runs only inside the media-processor, after the file
passed authentication, type and size validation, malware scanning, binding and hashing.

* **Engine.** Tesseract (``tesseract`` CLI, TSV output) through ``ToolRunner``: a fixed argument
  list, a local temporary path, no shell, a timeout and resource limits (D-047 item 6). The image
  is first normalized with Pillow (greyscale, dark mode inverted, small images upscaled).
* **Extraction** (pure, testable without Tesseract), written for screenshots of many UPI and
  bank apps, not one provider (owner, D-080 item 4): the UTR/reference (a labelled token, or a
  12-digit UPI reference), the amount (a currency-marked value, preferring a labelled line), the
  route (UPI or bank keywords; a QR payment is a UPI payment), the provider, the transaction
  date and time (parsed from the common Indian formats), the payee and the payer (name, UPI ID,
  masked account digits; the payee's IFSC) and the transaction status (successful, failed,
  pending). Each value carries the confidence of the words it came from (0–100).
* **Never a guess.** A field that is unclear, malformed or read in two contradictory ways gets
  no value; the matcher then holds the order for review instead of trusting OCR.
"""

from __future__ import annotations

import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, time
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
    r"(?:\bUTR\b(?:\s*(?:No\.?|Number))?|\bRRN\b|"
    r"\bUPI\s*(?:transaction\s*)?(?:Ref(?:erence)?|ID)\b(?:\s*(?:No\.?|Number))?|"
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
    ("AMAZON_PAY", re.compile(r"\bAmazon\s*Pay\b", re.IGNORECASE)),
    ("CRED", re.compile(r"\bCRED\b")),
    ("MOBIKWIK", re.compile(r"\bMobiKwik\b", re.IGNORECASE)),
    ("WHATSAPP_PAY", re.compile(r"\bWhatsApp\b", re.IGNORECASE)),
    ("FREECHARGE", re.compile(r"\bFreecharge\b", re.IGNORECASE)),
    (
        "BANK_APP",
        re.compile(
            r"\b(?:YONO|SBI|HDFC|ICICI|iMobile|Axis|Kotak|PNB|Bank\s+of\s+Baroda|Canara|"
            r"Union\s+Bank|IDFC|Yes\s+Bank|IndusInd|Federal\s+Bank)\b",
            re.IGNORECASE,
        ),
    ),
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
# Party labels across UPI and bank apps. The payee is who received the money; the payer who
# sent it (a seller's "Received from" line names the payer).
_PAYEE_PARTY = re.compile(
    r"^\s*(?:Paid\s+to|Sent\s+to|Transferred\s+to|Credited\s+to|Payment\s+to|To|"
    r"Banking\s+name|Beneficiary(?:\s+(?:name|account|a/c))?|Payee(?:\s+name)?|Receiver)\b"
    r"\s*:?\s*(.*)$",
    re.IGNORECASE,
)
_PAYER_PARTY = re.compile(
    r"^\s*(?:Received\s+from|Paid\s+by|From|Sender(?:\s+name)?|Remitter(?:\s+name)?|"
    r"Debited\s+from|Payer(?:\s+name)?)\b\s*:?\s*(.*)$",
    re.IGNORECASE,
)
_MASKED_ACCOUNT = re.compile(
    r"(?:[Xx*•]{2,}[\s-]*(\d{4})\b)|(?:\bending\s+(?:in|with)\s*(\d{4})\b)|"
    r"(?:\bA/?c(?:count)?\s*(?:No\.?|Number)?\s*[:.-]?\s*\d{0,14}?(\d{4})\b)",
    re.IGNORECASE,
)
_IFSC = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,118}[A-Za-z.]$")
_FAILED_WORDS = re.compile(
    r"\b(?:unsuccessful|failed|failure|declined|rejected|reversed)\b", re.IGNORECASE
)
_PENDING_WORDS = re.compile(r"\b(?:pending|processing|in\s+progress|awaiting)\b", re.IGNORECASE)
_SUCCESS_WORDS = re.compile(r"\b(?:successful(?:ly)?|success|completed)\b", re.IGNORECASE)
_MONTH_NUMBERS: Final = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
_DATE_FORMS: Final = (
    # 12 Mar 2026 / 12 March, 2026
    re.compile(rf"\b(?P<d>\d{{1,2}})\s+(?P<mon>{_MONTHS})\s*,?\s+(?P<y>\d{{4}})\b", re.I),
    # Mar 12, 2026
    re.compile(rf"\b(?P<mon>{_MONTHS})\s+(?P<d>\d{{1,2}})\s*,?\s+(?P<y>\d{{4}})\b", re.I),
    # 2026-03-12
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b"),
    # 12/03/2026, 12-03-26 (day first, as Indian apps show it)
    re.compile(r"\b(?P<d>\d{1,2})[/-](?P<m>\d{1,2})[/-](?P<y>\d{4}|\d{2})\b"),
)
_TIME = re.compile(r"\b(?P<h>\d{1,2}):(?P<min>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ap>[AaPp][Mm])?\b")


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
    txn_date: date | None = None
    txn_time: time | None = None
    datetime_confidence: int | None = None
    payer: PartyReading | None = None
    payee_party: PartyReading | None = None
    transaction_status: str | None = None  # SUCCESS, FAILED, PENDING
    transaction_status_confidence: int | None = None


@dataclass(frozen=True, slots=True)
class PartyReading:
    """One side of the transfer as the screenshot shows it (any part may be missing)."""

    name: str | None = None
    name_confidence: int | None = None
    vpa: str | None = None
    account_last4: str | None = None
    ifsc: str | None = None
    identifier_confidence: int | None = None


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


def _clean_name(raw: str) -> str | None:
    text = _VPA.sub(" ", raw)
    text = _MASKED_ACCOUNT.sub(" ", text)
    text = re.sub(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b", " ", text)  # an IFSC
    text = re.sub(r"\b(?:IFSC|UPI|ID|A/?c|Account|No\.?|Number)\b", " ", text, flags=re.I)
    text = re.sub(r"[()\[\]{}:|,]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .-")
    if not text or not _NAME.fullmatch(text) or sum(ch.isalpha() for ch in text) < 2:
        return None
    return text[:120]


def _party(lines: list[OcrLine], label: re.Pattern[str]) -> PartyReading | None:
    """The party a label names: the rest of its line, plus the next line when that line carries
    no label of its own. Two labelled lines that disagree give no value for that field."""
    names: dict[str, int] = {}
    spelled: dict[str, str] = {}  # the name as shown, by its case-folded form
    vpas: dict[str, int] = {}
    accounts: dict[str, int] = {}
    ifscs: dict[str, int] = {}
    for index, line in enumerate(lines):
        match = label.match(line.text)
        if match is None:
            continue
        context = [(match.group(1), line)]
        if index + 1 < len(lines):
            following = lines[index + 1]
            if not (_PAYEE_PARTY.match(following.text) or _PAYER_PARTY.match(following.text)):
                context.append((following.text, following))
        for fragment, source in context:
            name = _clean_name(fragment)
            if name is not None and name.upper() not in names:
                names[name.upper()] = source.conf_of(name)
                spelled[name.upper()] = name
            for vpa in _VPA.findall(fragment):
                vpas.setdefault(vpa.lower(), source.conf_of(vpa))
            for groups in _MASKED_ACCOUNT.findall(fragment):
                digits = next((g for g in groups if g), None)
                if digits:
                    accounts.setdefault(digits, source.conf_of(digits))
            for code in _IFSC.findall(fragment.upper()):
                ifscs.setdefault(code, source.conf_of(code))

    def one(values: dict[str, int]) -> tuple[str | None, int | None]:
        if len(values) != 1:
            return None, None  # absent, or contradictory
        return next(iter(values.items()))

    name, name_conf = one(names)
    name = None if name is None else spelled[name]
    vpa, vpa_conf = one(vpas)
    account, account_conf = one(accounts)
    ifsc, ifsc_conf = one(ifscs)
    identifier = [c for c in (vpa_conf, account_conf, ifsc_conf) if c is not None]
    if name is None and vpa is None and account is None and ifsc is None:
        return None
    return PartyReading(
        name=name,
        name_confidence=name_conf,
        vpa=vpa,
        account_last4=account,
        ifsc=ifsc,
        identifier_confidence=min(identifier) if identifier else None,
    )


def _date_of(match: re.Match[str]) -> date | None:
    parts = match.groupdict()
    try:
        year = int(parts["y"])
        if year < 100:
            year += 2000
        month = _MONTH_NUMBERS[parts["mon"][:3].lower()] if parts.get("mon") else int(parts["m"])
        return date(year, month, int(parts["d"]))
    except (KeyError, ValueError):
        return None  # malformed: no value


def _time_of(match: re.Match[str]) -> time | None:
    hour, minute = int(match.group("h")), int(match.group("min"))
    second = int(match.group("s") or 0)
    meridiem = (match.group("ap") or "").lower()
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    try:
        return time(hour, minute, second)
    except ValueError:
        return None


def _datetime(lines: list[OcrLine]) -> tuple[date | None, time | None, int | None]:
    """The transaction date (and its time, from the same line or the only time shown). Two
    different dates, or a malformed one, give no date."""
    dates: dict[date, tuple[OcrLine, re.Match[str]]] = {}
    for line in lines:
        for form in _DATE_FORMS:
            for match in form.finditer(line.text):
                parsed = _date_of(match)
                if parsed is None:
                    return None, None, None
                dates.setdefault(parsed, (line, match))
    if len(dates) != 1:
        return None, None, None
    found, (line, match) = next(iter(dates.items()))
    times = [t for t in (_time_of(m) for m in _TIME.finditer(line.text)) if t is not None]
    if not times:
        times = [
            t
            for t in (_time_of(m) for other in lines for m in _TIME.finditer(other.text))
            if t is not None
        ]
    found_time = times[0] if len(set(times)) == 1 else None
    return found, found_time, line.conf_of(match.group(0))


def _status(lines: list[OcrLine]) -> tuple[str | None, int | None]:
    hits: dict[str, int] = {}
    for line in lines:
        if _PAYER_PARTY.match(line.text):
            continue  # "Received from …" names a party, not a status
        for code, pattern in (
            ("FAILED", _FAILED_WORDS),
            ("PENDING", _PENDING_WORDS),
            ("SUCCESS", _SUCCESS_WORDS),
        ):
            match = pattern.search(line.text)
            if match is not None and not (
                code == "SUCCESS" and _FAILED_WORDS.search(line.text) is not None
            ):
                hits.setdefault(code, line.conf_of(match.group(0)))
    if len(hits) != 1:
        return None, None  # absent, or contradictory (for example "successful" and "failed")
    return next(iter(hits.items()))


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
    txn_date, txn_time, datetime_conf = _datetime(lines)
    payer_party = _party(lines, _PAYER_PARTY)
    payee_party = _party(lines, _PAYEE_PARTY)
    txn_status, status_conf = _status(lines)
    fields = [
        name
        for name, value in (
            ("UTR", utr),
            ("AMOUNT", amount),
            ("ROUTE", route),
            ("PROVIDER", provider),
            ("DATETIME", datetime_match),
            ("PAYEE", payee),
            ("TXN_DATE", txn_date),
            ("TXN_TIME", txn_time),
            ("PAYER_PARTY", payer_party),
            ("PAYEE_PARTY", payee_party),
            ("TXN_STATUS", txn_status),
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
        txn_date=txn_date,
        txn_time=txn_time,
        datetime_confidence=datetime_conf,
        payer=payer_party,
        payee_party=payee_party,
        transaction_status=txn_status,
        transaction_status_confidence=status_conf,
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
