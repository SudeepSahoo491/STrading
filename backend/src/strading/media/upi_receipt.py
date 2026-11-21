"""UPI receipt extraction over PP-OCRv6 text lines (owner, 2026-11-22; D-060, D-080 item 4).

The OCR engine returns text lines with a box and a recognition score. This module turns them into
the payment fields of one UPI receipt, deterministically:

* **Direction.** Whether the screenshot shows money sent (the payer's screen) or received (the
  payee's screen), from the receipt's own words ("Paid to", "Received from", "Money sent",
  Google Pay's "To …"/"From …" heading). Phrases that name the *other* side's app ("Sent using
  Paytm UPI", "Paid via MobiKwik", "Payment from PhonePe") are never cues.
* **Parties.** The payer and the payee (name, full UPI ID, the visible tail of a masked UPI ID,
  the last four account digits) from labelled lines and their geometry. A masked UPI ID
  (``******1234@ybl``, ``…ab12@okaxis``) is never reported as a full one.
* **Amount.** A currency-marked value, or the receipt's large hero number whose rupee sign the
  engine dropped or misread. Balances, cashback, offers and adverts never count. "Rupees … Only"
  must agree when shown.
* **UTR.** The 12-digit UPI reference (labelled "UTR", "UPI transaction ID", "UPI Ref No",
  "Bank reference ID", …); app order IDs and long transaction IDs never count.
* **Date and time** of the transaction (never the phone's status-bar clock); a date without a
  year keeps only its month and day.
* **Provider** from each app's own signature ("Google transaction ID", "MobiKwik Order ID", …).

**Never a guess.** A field read in two different ways, or not read clearly, gets no value; the
matcher then holds the order for staff review. Recognition confidence alone never makes a value
correct: every value must also pass its format and context rules. Nothing is corrected silently
(no digit substitution) and nothing missing is invented.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, time
from statistics import median
from typing import Final, Literal

Direction = Literal["SENT", "RECEIVED"]


@dataclass(frozen=True, slots=True)
class TextLine:
    """One line the OCR engine returned: its text, recognition score (0–1) and box (pixels)."""

    text: str
    score: float
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def height(self) -> int:
        return max(1, self.y2 - self.y1)

    @property
    def confidence(self) -> int:
        return max(0, min(100, round(self.score * 100)))


@dataclass(frozen=True, slots=True)
class Party:
    name: str | None = None
    name_confidence: int | None = None
    vpa: str | None = None  # a full UPI ID only
    vpa_masked_tail: str | None = None  # the visible part of a masked UPI ID
    account_last4: str | None = None
    ifsc: str | None = None
    identifier_confidence: int | None = None


@dataclass(frozen=True, slots=True)
class UpiReceipt:
    provider: str | None = None
    direction: Direction | None = None
    amount_paise: int | None = None
    amount_confidence: int | None = None
    utr: str | None = None
    utr_confidence: int | None = None
    txn_date: date | None = None
    month_day: tuple[int, int] | None = None  # kept when the screen shows no year
    txn_time: time | None = None
    datetime_text: str | None = None
    datetime_confidence: int | None = None
    status: str | None = None  # SUCCESS, FAILED, PENDING
    status_confidence: int | None = None
    route: str | None = None
    payer: Party = field(default_factory=Party)
    payee: Party = field(default_factory=Party)
    mean_confidence: int | None = None
    ambiguities: tuple[str, ...] = ()


# ---- text helpers --------------------------------------------------------------------------


def _norm(text: str) -> str:
    """NFKC, accents removed, single spaces."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(
        ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", text).strip()


def _key(name: str) -> str:
    return re.sub(r"[^A-Z]", "", name.upper())


# Phrases that name the other side's app or describe a step, never this receipt's own facts.
_BRANDS = (
    r"(?:GOOGLE\s*PAY|G\s*PAY|PHONE\s*PE|PAYTM|NAVI|MOBIKWIK|BHIM|AMAZON\s*PAY|FREECHARGE|CRED|"
    r"SUPER\.?\s*MONEY)"
)
_FOREIGN_APP = re.compile(
    rf"\b(?:SENT\s+USING|PAID\s+(?:SUPER\s+FAST\s+WITH|SECURELY\s+ON|VIA|USING|WITH)|"
    rf"PAYMENT\s+FROM|VIA|USING|WITH|ON)\s+{_BRANDS}\b[^\n]*",
    re.IGNORECASE,
)
_STEP_PHRASES = re.compile(
    r"\bPAYMENT\s+(?:INITIATED|TRANSFERRED|RECEIVED)\s+(?:BY|FROM)\b", re.IGNORECASE
)

# ---- provider --------------------------------------------------------------------------------

_SIGNATURES: Final[tuple[tuple[str, re.Pattern[str], bool], ...]] = (
    # Each entry: the provider, its signature, and whether only the header is searched.
    ("BHIM", re.compile(r"BHARAT'?S\s+OWN\s+PAYMENTS\s+APP", re.I), False),
    ("AMAZON_PAY", re.compile(r"\bAMAZON\s+REFERENCE\s+ID\b", re.I), False),
    ("GOOGLE_PAY", re.compile(r"\bGOOGLE\s+TRANSACTION\s+ID\b", re.I), False),
    (
        "PHONEPE",
        re.compile(r"\bPHONEPE\s+TRANSACTION\s+ID\b|\bCONTACT\s+PHONEPE\s+SUPPORT\b", re.I),
        False,
    ),
    ("MOBIKWIK", re.compile(r"\bMOBIKWIK\s+ORDER\s+ID\b", re.I), False),
    ("PAYTM", re.compile(r"\bUPI\s+REF\s+NO\b", re.I), False),  # with a Paytm mark, below
    ("NAVI", re.compile(r"\bNAV[I1L]\b", re.I), True),
    ("FREECHARGE", re.compile(r"\bFREECHARGE", re.I), True),
    ("SUPER_MONEY", re.compile(r"\bSUPER\.?\s*MONEY\b", re.I), True),
)
_PAYTM_MARK = re.compile(r"\bPAY[TF]M\b|\bPAYTM", re.I)
_BRAND_MENTIONS: Final = (
    ("GOOGLE_PAY", re.compile(r"\bGOOGLE\s*PAY\b|\bGPAY\b", re.I)),
    ("PHONEPE", re.compile(r"\bPHONE\s*PE\b", re.I)),
    ("PAYTM", re.compile(r"\bPAYTM\b", re.I)),
    ("BHIM", re.compile(r"\bBHIM\b", re.I)),
    ("AMAZON_PAY", re.compile(r"\bAMAZON\s*PAY\b", re.I)),
    ("CRED", re.compile(r"\bCRED\b")),
    ("MOBIKWIK", re.compile(r"\bMOBIKWIK\b", re.I)),
    ("WHATSAPP_PAY", re.compile(r"\bWHATSAPP\b", re.I)),
    ("FREECHARGE", re.compile(r"\bFREECHARGE\b", re.I)),
    ("NAVI", re.compile(r"\bNAVI\b", re.I)),
    (
        "BANK_APP",
        re.compile(
            r"\b(?:YONO|SBI|HDFC|ICICI|IMOBILE|AXIS|KOTAK|PNB|BANK\s+OF\s+BARODA|CANARA|"
            r"UNION\s+BANK|IDFC|YES\s+BANK|INDUSIND|FEDERAL\s+BANK)\b",
            re.I,
        ),
    ),
)
_HEADER_SHARE: Final = 0.22  # app logos sit in the top part of the receipt


def _provider(lines: list[TextLine], height: int) -> str | None:
    cleaned = [(_FOREIGN_APP.sub(" ", _norm(line.text)), line) for line in lines]
    whole = "\n".join(text for text, _ in cleaned)
    header = " ".join(text for text, line in cleaned if line.y1 < height * _HEADER_SHARE)
    found: set[str] = set()
    for provider, pattern, header_only in _SIGNATURES:
        source = header if header_only else whole
        if pattern.search(source) is None:
            continue
        if provider == "PAYTM" and _PAYTM_MARK.search(whole) is None:
            continue
        found.add(provider)
    if not found:  # an app without a profile: one clear brand mention, the other side's removed
        found = {provider for provider, pattern in _BRAND_MENTIONS if pattern.search(whole)}
    return next(iter(found)) if len(found) == 1 else None


# ---- direction and status ------------------------------------------------------------------

_RECEIVED_CUES = re.compile(
    r"^\W*(?:[a-z]\s+)?RECEIVED\W*$|\bMONEY\s+RECEIVED\b|\bPAYMENT\s+RECEIVED\b|"
    r"\bRECEIVED\s+(?:FROM|IN|AT)\b|\bCREDITED\s+(?:TO|ACCOUNT)\b",
    re.IGNORECASE,
)
_SENT_CUES = re.compile(
    r"^\W*(?:[a-z]\s+)?PAID\W*$|\bPAID\s+(?:SUCCESSFULLY|TO|AT)\b|\bPAYMENT\s+SUCCESSFUL\b|"
    r"\b(?:MONEY\s+)?SENT\s+SUCCESSFULLY\b|\bSENT\s+TO\b|\bDEBITED\s+(?:FROM|ACCOUNT)\b|"
    r"\bPAY\s+AGAIN\b|\bSEND\s+AGAIN\b",
    re.IGNORECASE,
)
_HEADING_CUE = re.compile(
    r"^\W*(?:[a-z]\s+)?(?:PAID|RECEIVED)\W*$|^\W*(?:MONEY|PAYMENT)\s+RECEIVED\W*$", re.IGNORECASE
)
_FAILED = re.compile(r"\b(?:UNSUCCESSFUL|FAILED|FAILURE|DECLINED|REJECTED|REVERSED)\b", re.I)
_PENDING = re.compile(r"\b(?:PENDING|PROCESSING|IN\s+PROGRESS|AWAITING)\b", re.I)
_SUCCESS = re.compile(r"\b(?:SUCCESSFUL(?:LY)?|SUCCESS|COMPLETED)\b", re.I)


def _cue_text(line: TextLine) -> str:
    text = _FOREIGN_APP.sub(" ", _norm(line.text))
    return _STEP_PHRASES.sub(" ", text) if _STEP_PHRASES.search(text) else text


def _direction(lines: list[TextLine], heading: tuple[str, TextLine] | None) -> Direction | None:
    sent = received = False
    for line in lines:
        text = _cue_text(line)
        if _STEP_PHRASES.search(_norm(line.text)):
            continue  # BHIM's process steps name both sides on every receipt
        sent |= _SENT_CUES.search(text) is not None
        received |= _RECEIVED_CUES.search(text) is not None
    if heading is not None:  # Google Pay's "To …" / "From …" heading
        sent |= heading[0] == "TO"
        received |= heading[0] == "FROM"
    if sent == received:
        return None  # none, or both: not clear
    return "SENT" if sent else "RECEIVED"


def _status(lines: list[TextLine]) -> tuple[str | None, int | None]:
    hits: dict[str, int] = {}
    for line in lines:
        text = _cue_text(line)
        if _FAILED.search(text):
            hits.setdefault("FAILED", line.confidence)
        elif _PENDING.search(text):
            hits.setdefault("PENDING", line.confidence)
        elif _SUCCESS.search(text) or _HEADING_CUE.search(text):
            # A "Paid" / "Received" heading is the app's own completed state.
            hits.setdefault("SUCCESS", line.confidence)
    if len(hits) != 1:
        return None, None
    return next(iter(hits.items()))


# ---- UTR -------------------------------------------------------------------------------------

_UTR_LABEL = re.compile(
    r"\bUTR\b|\bRRN\b|\bUPI\s+(?:TRANSACTION|TXN)\s+ID\b|\bUPI\s+REF(?:ERENCE)?\s*(?:NO|ID|NUMBER)?\b|"
    r"\bBANK\s+REF(?:ERENCE)?\s*(?:ID|NO)?\b|^\W*TRANSACTION\s+ID\W*$|\bREF(?:ERENCE)?\s+(?:NO|ID)\b",
    re.IGNORECASE,
)
_RRN = re.compile(r"(?<![0-9A-Za-z])([0-9]{4} ?[0-9]{4} ?[0-9]{4})(?![0-9])")


def _near_below(line: TextLine, lines: list[TextLine], width: int) -> list[TextLine]:
    """Lines just under ``line`` in the same column."""
    gap = 2.4 * line.height
    return [
        other
        for other in lines
        if other is not line
        and line.y1 + line.height * 0.5 < other.y1 <= line.y2 + gap
        and abs(other.x1 - line.x1) <= width * 0.08
    ]


def _same_row_right(line: TextLine, lines: list[TextLine]) -> list[TextLine]:
    centre = (line.y1 + line.y2) / 2
    return [
        other
        for other in lines
        if other is not line
        and other.x1 >= line.x2 - 2
        and abs((other.y1 + other.y2) / 2 - centre) <= max(line.height, other.height) * 0.6
    ]


def _utr(lines: list[TextLine], width: int) -> tuple[str | None, int | None, bool]:
    """``(utr, confidence, ambiguous)``."""
    labelled: dict[str, int] = {}
    for line in lines:
        text = _norm(line.text)
        label = _UTR_LABEL.search(text)
        if label is None:
            continue
        sources = [(text[label.end() :], line)]
        sources += [(_norm(o.text), o) for o in _same_row_right(line, lines)]
        sources += [(_norm(o.text), o) for o in _near_below(line, lines, width)]
        for candidate_text, source in sources:
            match = _RRN.search(candidate_text)
            if match is not None:
                labelled.setdefault(match.group(1).replace(" ", ""), source.confidence)
                break
    if len(labelled) == 1:
        utr, conf = next(iter(labelled.items()))
        return utr, conf, False
    if len(labelled) > 1:
        return None, None, True
    bare: dict[str, int] = {}
    for line in lines:
        for match in _RRN.finditer(_norm(line.text)):
            bare.setdefault(match.group(1).replace(" ", ""), line.confidence)
    if len(bare) == 1:
        utr, conf = next(iter(bare.items()))
        return utr, round(conf * 0.8), False  # unlabelled: lower confidence
    return None, None, len(bare) > 1


# ---- amount ----------------------------------------------------------------------------------

_NUMBER = r"([0-9]{1,3}(?:,[0-9]{2,3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)"
# A number glued to letters ("₹1Lakh") is an offer, never the payment.
_MARKED = re.compile(rf"(?:₹|\bRS\.?|\bINR)\s*{_NUMBER}(?![0-9,A-Za-z])", re.IGNORECASE)
_HERO = re.compile(rf"^\s*(?P<sign>[^\x00-\x7F]|[~<%=?#*\[`^])?\s*{_NUMBER}\s*\.?\s*$")
_NOT_PAYMENT = re.compile(
    r"\b(?:BALANCE|CASHBACK|COINS?|REWARDS?|OFFERS?|UP\s*TO|UPTO|LAKH|CRORE|CREDIT\s+ON|"
    r"WITHOUT\s+PIN|SAVE|EARN|WIN|LIMIT|GET|FLAT|MIN(?:IMUM)?)\b",
    re.IGNORECASE,
)
_HERO_TALL: Final = 2.4  # the amount is printed this much taller than the receipt's text
_WORDS = {
    "ZERO": 0, "ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5, "SIX": 6, "SEVEN": 7,
    "EIGHT": 8, "NINE": 9, "TEN": 10, "ELEVEN": 11, "TWELVE": 12, "THIRTEEN": 13,
    "FOURTEEN": 14, "FIFTEEN": 15, "SIXTEEN": 16, "SEVENTEEN": 17, "EIGHTEEN": 18,
    "NINETEEN": 19, "TWENTY": 20, "THIRTY": 30, "FORTY": 40, "FIFTY": 50, "SIXTY": 60,
    "SEVENTY": 70, "EIGHTY": 80, "NINETY": 90,
}  # fmt: skip
_SCALES = {
    "HUNDRED": 100,
    "THOUSAND": 1_000,
    "LAKH": 100_000,
    "LAKHS": 100_000,
    "CRORE": 10_000_000,
}
_IN_WORDS = re.compile(r"\bRUPEES?\s+([A-Z\s-]+?)\s+ONLY\b", re.IGNORECASE)


def _to_paise(raw: str) -> int | None:
    value = raw.replace(",", "")
    whole, _, fraction = value.partition(".")
    if not whole.isdigit() or (fraction and not fraction.isdigit()):
        return None
    paise = int(whole) * 100 + int((fraction + "00")[:2])
    return paise if paise > 0 else None


def _words_to_rupees(words: str) -> int | None:
    total = current = 0
    for word in re.split(r"[\s-]+", words.upper()):
        if not word or word == "AND":
            continue
        if word in _WORDS:
            current += _WORDS[word]
        elif word == "HUNDRED":
            current *= 100
        elif word in _SCALES:
            total += max(current, 1) * _SCALES[word]
            current = 0
        else:
            return None  # an unknown word: no value
    total += current
    return total or None


def _excluded(line: TextLine, lines: list[TextLine], width: int) -> bool:
    """Balances, cashback, offers and adverts, also when the words sit on the line above."""
    if _NOT_PAYMENT.search(_norm(line.text)):
        return True
    above = [
        other
        for other in lines
        if other.y2 <= line.y1 + 2
        and line.y1 - other.y2 <= line.height * 1.2
        and abs(other.x1 - line.x1) <= width * 0.08
    ]
    return any(_NOT_PAYMENT.search(_norm(other.text)) for other in above)


def _amount(lines: list[TextLine], width: int) -> tuple[int | None, int | None, bool]:
    """``(paise, confidence, ambiguous)``."""
    usual = median([line.height for line in lines]) if lines else 0
    found: dict[int, int] = {}
    for line in lines:
        if _excluded(line, lines, width):
            continue
        text = _norm(line.text)
        for match in _MARKED.finditer(text):
            paise = _to_paise(match.group(1))
            if paise is not None:
                found[paise] = max(found.get(paise, 0), line.confidence)
        if _MARKED.search(text) is None and line.height >= usual * _HERO_TALL:
            hero = _HERO.match(text)
            if hero is not None:  # the hero number; its rupee sign dropped or misread
                paise = _to_paise(hero.group(2))
                if paise is not None:
                    found[paise] = max(found.get(paise, 0), line.confidence)
    in_words = {
        rupees * 100
        for line in lines
        for m in _IN_WORDS.finditer(_norm(line.text))
        if (rupees := _words_to_rupees(m.group(1))) is not None
    }
    if len(found) != 1:
        return None, None, len(found) > 1
    paise, conf = next(iter(found.items()))
    if in_words and in_words != {paise}:
        return None, None, True  # the figure and the words disagree
    return paise, conf, False


# ---- date and time ---------------------------------------------------------------------------

_MONTHS: Final = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}  # fmt: skip
_MON = (
    r"(?P<mon>JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUNE?|JULY?|AUG(?:UST)?|"
    r"SEPT?(?:EMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)"
)
_DAY_FIRST = re.compile(
    rf"\b(?P<d>[0-9]{{1,2}})(?:ST|ND|RD|TH)?\s+{_MON}\.?\s*,?\s*['’‘`]?\s*(?P<y>[0-9]{{4}}|[0-9]{{2}})(?![0-9:])",  # noqa: RUF001 - OCR returns curly quotes
    re.IGNORECASE,
)
_MONTH_FIRST = re.compile(
    rf"\b{_MON}\.?\s+(?P<d>[0-9]{{1,2}})(?:ST|ND|RD|TH)?\s*,?\s+(?P<y>[0-9]{{4}})\b", re.IGNORECASE
)
_NUMERIC = re.compile(
    r"\b(?:(?P<y1>[0-9]{4})-(?P<m1>[0-9]{1,2})-(?P<d1>[0-9]{1,2})|"
    r"(?P<d2>[0-9]{1,2})[/-](?P<m2>[0-9]{1,2})[/-](?P<y2>[0-9]{4}))\b"
)
_NO_YEAR = re.compile(
    rf"\b{_MON}\.?\s+(?P<d>[0-9]{{1,2}})(?:ST|ND|RD|TH)?\b(?!\s*,?\s*[0-9]{{4}})", re.IGNORECASE
)
_TIME = re.compile(
    r"(?<![0-9])(?P<h>[0-9]{1,2}):(?P<min>[0-9]{2})(?::(?P<s>[0-9]{2}))?\s*(?P<ap>[AP]\.?\s?M\.?)?(?![0-9])",
    re.IGNORECASE,
)
_STATUS_BAR: Final = 0.035  # the phone's own clock and icons


def _make_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def _dates_in(text: str) -> tuple[list[date | None], list[tuple[int, int]]]:
    full: list[date | None] = []
    for match in _DAY_FIRST.finditer(text):
        full.append(_make_date(int(match["y"]), _MONTHS[match["mon"][:3].upper()], int(match["d"])))
    for match in _MONTH_FIRST.finditer(text):
        full.append(_make_date(int(match["y"]), _MONTHS[match["mon"][:3].upper()], int(match["d"])))
    for match in _NUMERIC.finditer(text):
        if match["y1"]:
            full.append(_make_date(int(match["y1"]), int(match["m1"]), int(match["d1"])))
        else:
            full.append(_make_date(int(match["y2"]), int(match["m2"]), int(match["d2"])))
    partial: list[tuple[int, int]] = []
    if not full:
        for match in _NO_YEAR.finditer(text):
            month, day = _MONTHS[match["mon"][:3].upper()], int(match["d"])
            if _make_date(2000, month, day) is not None:
                partial.append((month, day))
    return full, partial


def _time_in(text: str) -> list[time | None]:
    times: list[time | None] = []
    for match in _TIME.finditer(text):
        hour, minute, second = int(match["h"]), int(match["min"]), int(match["s"] or 0)
        meridiem = re.sub(r"[^AP]", "", (match["ap"] or "").upper())
        if meridiem:
            if not 1 <= hour <= 12:
                times.append(None)
                continue
            hour = hour % 12 + (12 if meridiem == "P" else 0)
        try:
            times.append(time(hour, minute, second))
        except ValueError:
            times.append(None)
    return times


def _datetime(
    lines: list[TextLine], width: int
) -> tuple[date | None, tuple[int, int] | None, time | None, str | None, int | None, bool]:
    """``(date, month_day, time, text, confidence, ambiguous)``. The time comes only from the
    date's own line or the line just under it (never the status bar)."""
    full: dict[date, TextLine] = {}
    partial: dict[tuple[int, int], TextLine] = {}
    for line in lines:
        dates, month_days = _dates_in(_norm(line.text))
        if any(d is None for d in dates):
            return None, None, None, None, None, True  # malformed: no value
        for found in dates:
            if found is not None:
                full.setdefault(found, line)
        for month_day in month_days:
            partial.setdefault(month_day, line)
    if len(full) > 1 or (not full and len(partial) > 1):
        return None, None, None, None, None, True
    if full:
        found_date, line = next(iter(full.items()))
        month_day = (found_date.month, found_date.day)
    elif partial:
        found_date = None
        month_day, line = next(iter(partial.items()))
    else:
        return None, None, None, None, None, False
    times = [t for t in _time_in(_norm(line.text)) if t is not None]
    text = _norm(line.text)
    if not times:
        for other in sorted(_near_below(line, lines, width), key=lambda o: o.y1)[:1]:
            times = [t for t in _time_in(_norm(other.text)) if t is not None]
            if times:
                text = f"{text} {_norm(other.text)}"
    found_time = times[0] if len(set(times)) == 1 else None
    return found_date, month_day, found_time, text[:40], line.confidence, len(set(times)) > 1


# ---- parties ---------------------------------------------------------------------------------

_VPA = re.compile(r"(?P<local>[A-Za-z0-9._\-*•…·]+)@(?P<handle>[A-Za-z][A-Za-z0-9.\-]{1,63})")
_MASK = "*•…·."
_FULL_LOCAL = re.compile(r"^[a-z0-9][a-z0-9._-]{1,255}$")
_X_MASK = re.compile(r"^[Xx]{3,}(?=[0-9])")
_ACCOUNT = re.compile(
    r"(?:[Xx*•]{2,}\s*-?\s*|\bBANK\s*-\s*|\bBANK\s+OF\s+[A-Z]+\s+|\bINDIA\s+)(?P<d>[0-9]{4})\b",
    re.IGNORECASE,
)
_NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,60}[A-Za-z]$")
_IFSC = re.compile(r"\b([A-Z]{4}0[A-Z0-9]{6})\b")
_NOT_A_NAME = re.compile(
    r"\b(?:WALLET|UPI|BANK|PAYMENTS?|ACCOUNT|ID|SUPPORT|HISTORY|AGAIN|SENDER|DETAILS|SHARE|HELP|"
    r"SPLIT|EXPENSE|TRANSACTION|TRANSFER|RECEIPT|BALANCE|REMARKS?|SUCCESSFUL(?:LY)?|COMPLETED|"
    r"RECEIVED|PAID|SENT|MONEY|AMOUNT|ONLY|RUPEES?|COPY|CASHBACK|ORDER|STATUS)\b",
    re.IGNORECASE,
)
_STOP = re.compile(
    r"\b(?:VIEW\s+HISTORY|PAY\s+AGAIN|PAY\s+SENDER|SEND\s+AGAIN|SHARE|HELP|TRANSFER\s+DETAILS|"
    r"TRANSACTION\s+ID|ORDER\s+ID|REFERENCE\s+ID|UTR|PAID\s+AT|RECEIVED\s+AT|BANKING\s+NAME|"
    r"SENT\s+TO|DEBITED|CREDITED|REMARKS|DATE)\b",
    re.IGNORECASE,
)

Role = Literal["PAYER", "PAYEE"]
# (pattern, role, where the value is): "rest" = the rest of the line (+ wrapped lines),
# "below" = the lines under the label, "right" = the same row to the right.
_LABELS: Final[tuple[tuple[re.Pattern[str], Role | Literal["COUNTERPARTY"], str], ...]] = (
    (re.compile(r"^\W*PAYMENT\s+INITIATED\s+BY\s+(?P<rest>.+)$", re.I), "PAYER", "rest"),
    (re.compile(r"^\W*PAYMENT\s+RECEIVED\s+BY\s+(?P<rest>.+)$", re.I), "PAYEE", "rest"),
    # Account and source labels name a bank, a wallet or a UPI ID, never a person.
    (re.compile(r"^\W*FROM\s+UPI\s+ID\W*$", re.I), "PAYER", "below_ids"),
    (re.compile(r"^\W*TO\s+UPI\s+ID\W*$", re.I), "PAYEE", "below_ids"),
    (re.compile(r"^\W*DEBITED\s+(?:ACCOUNT|FROM)\W*$", re.I), "PAYER", "below_ids"),
    (re.compile(r"^\W*CREDITED\s+(?:ACCOUNT|TO)\W*$", re.I), "PAYEE", "below_ids"),
    (re.compile(r"^\W*RECEIVED\s+FROM\W*$", re.I), "PAYER", "below"),
    (re.compile(r"^\W*RECEIVED\s+IN\W*$", re.I), "PAYEE", "below_ids"),
    (re.compile(r"^\W*PAID\s+FROM\W*$", re.I), "PAYER", "below_ids"),
    (re.compile(r"^\W*PAID\s+TO\W*$", re.I), "PAYEE", "below"),
    (re.compile(r"^\W*SENT\s+TO\W*$", re.I), "PAYEE", "right_ids"),
    (re.compile(r"^\W*PAID\s+TO\s*:?\s+(?P<rest>[A-Za-z].*)$", re.I), "PAYEE", "rest"),
    (re.compile(r"^\W*RECEIVED\s+FROM\s*:?\s+(?P<rest>[A-Za-z].*)$", re.I), "PAYER", "rest"),
    # Bank transfers: the beneficiary is the payee.
    (re.compile(r"^\W*BENEFICIARY\s+(?:A/?C|ACCOUNT)\b(?P<rest>.*)$", re.I), "PAYEE", "rest_ids"),
    (re.compile(r"^\W*IFSC\b(?P<rest>.*)$", re.I), "PAYEE", "rest_ids"),
    (
        re.compile(r"^\W*BENEFICIARY(?:\s+NAME)?\s*:?\s*(?P<rest>[A-Za-z].*)$", re.I),
        "PAYEE",
        "rest",
    ),
    (re.compile(r"^\W*BANKING\s+NAME\W*$", re.I), "COUNTERPARTY", "below_or_right"),
    (re.compile(r"^\W*FROM\s*:\s*(?P<rest>.*)$", re.I), "PAYER", "rest"),
    (re.compile(r"^\W*TO\s*:\s*(?P<rest>.*)$", re.I), "PAYEE", "rest"),
    (re.compile(r"^\W*FROM\W*$", re.I), "PAYER", "below"),
    (re.compile(r"^\W*TO\W*$", re.I), "PAYEE", "below"),
    (re.compile(r"^\W*FROM\s+(?P<rest>[A-Za-z].*)$", re.I), "PAYER", "rest"),
    (re.compile(r"^\W*TO\s+(?P<rest>[A-Za-z].*)$", re.I), "PAYEE", "rest"),
)
_ANY_LABEL = re.compile(
    "|".join(p.pattern.replace("(?P<rest>", "(?:") for p, _, _ in _LABELS), re.IGNORECASE
)


@dataclass
class _Collected:
    names: dict[str, tuple[str, int]] = field(default_factory=dict)  # key -> (as shown, conf)
    vpas: dict[str, int] = field(default_factory=dict)
    tails: dict[str, int] = field(default_factory=dict)
    accounts: dict[str, int] = field(default_factory=dict)
    ifscs: dict[str, int] = field(default_factory=dict)

    def add_name(self, raw: str, conf: int) -> None:
        name = _clean_name(raw)
        if name is None:
            return
        key = _key(name)
        shown, best = self.names.get(key, (name, conf))
        # The same name read with and without its spaces: keep the spaced reading.
        if name.count(" ") > shown.count(" "):
            shown = name
        self.names[key] = (shown, max(best, conf))

    def add_identifiers(self, text: str, conf: int) -> None:
        for match in _VPA.finditer(text):
            local, handle = match["local"], match["handle"].lower().rstrip(".-")
            visible = local.lstrip(_MASK)
            masked = visible != local or _X_MASK.match(visible) is not None or not visible
            visible = _X_MASK.sub("", visible)
            if masked:
                if visible:
                    self.tails.setdefault(f"{visible.lower()}@{handle}", conf)
            elif _FULL_LOCAL.match(local.lower()):
                self.vpas.setdefault(f"{local.lower()}@{handle}", conf)
        for match in _ACCOUNT.finditer(_VPA.sub(" ", text)):
            self.accounts.setdefault(match["d"], conf)
        for match in _IFSC.finditer(text.upper()):
            self.ifscs.setdefault(match[1], conf)


_BRAND_WORDS = re.compile(rf"\b{_BRANDS}\b", re.IGNORECASE)


def _clean_name(raw: str) -> str | None:
    text = _FOREIGN_APP.sub(" ", _VPA.sub(" ", _norm(raw)))  # "… on Google Pay"
    if _BRAND_WORDS.search(text):
        return None  # an app's name, not a person's
    text = re.sub(r"\([^)]*\)", " ", text)  # "(State Bank of India)"
    text = re.sub(r"'s\s+account\b.*$", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bUPI\s+ID\b\s*:?", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" :.-•")
    if not text or _NAME.fullmatch(text) is None or _NOT_A_NAME.search(text):
        return None
    if re.fullmatch(r"[A-Z]{1,2}", text) or sum(ch.isalpha() for ch in text) < 3:
        return None  # an avatar's initials
    return text


def _column_below(
    label: TextLine, lines: list[TextLine], width: int, rows: int = 3
) -> list[TextLine]:
    """The value lines under a label, in its column, until the next label or a stop word."""
    out: list[TextLine] = []
    last = label
    for other in sorted(lines, key=lambda o: (o.y1, o.x1)):
        if other.y1 <= label.y1 + label.height * 0.5 or other is label:
            continue
        aligned = label.x1 - width * 0.06 <= other.x1 <= label.x1 + width * 0.3
        overlaps = other.x1 < label.x2 and other.x2 > label.x1  # centred layouts (Navi)
        if not (aligned or overlaps):
            continue
        if other.y1 - last.y2 > max(last.height, label.height) * 3.2:
            break
        text = _norm(other.text)
        if _ANY_LABEL.match(text) or _STOP.search(text) or _dates_in(text)[0] or _TIME.search(text):
            break
        out.append(other)
        last = other
        if len(out) >= rows:
            break
    return out


_NOT_A_HANDLE: Final = frozenset({"on", "via", "at", "upi", "and", "from", "to", "with"})


def _wrapped(line: TextLine, lines: list[TextLine], width: int) -> list[TextLine]:
    """A name or UPI ID that continues on the next line (BHIM wraps both)."""
    out: list[TextLine] = []
    for other in sorted(_near_below(line, lines, width), key=lambda o: o.y1)[:1]:
        text = _norm(other.text)
        if _ANY_LABEL.match(text) or _STOP.search(text):
            continue
        if (
            re.fullmatch(r"[A-Z][A-Z .'-]*", text)
            and len(text.split()) <= 2
            and re.search(r"[A-Z]$", _norm(line.text))
        ):
            out.append(other)  # an upper-case name continued
        elif (
            re.fullmatch(r"[a-z][a-z0-9.-]{2,}", text)
            and text not in _NOT_A_HANDLE
            and re.fullmatch(r"\S*@[a-z0-9.-]*", _norm(line.text))
        ):
            out.append(other)  # a UPI handle continued: the UPI ID filled its line
    return out


def _collect(  # noqa: PLR0912 - one branch per kind of label value
    lines: list[TextLine], width: int, direction: Direction | None, heading_line: TextLine | None
) -> tuple[_Collected, _Collected]:
    payer, payee = _Collected(), _Collected()
    for line in lines:
        text = _norm(line.text)
        for pattern, label_role, where in _LABELS:
            match = pattern.match(text)
            if match is None:
                continue
            role = label_role
            if role == "COUNTERPARTY":
                if direction is None:
                    break  # whose name it is depends on the direction
                role = "PAYEE" if direction == "SENT" else "PAYER"
            target = payer if role == "PAYER" else payee
            values: list[tuple[str, TextLine]] = []
            names = not where.endswith("_ids")
            if where in {"rest", "rest_ids"}:
                rest = match["rest"]
                wrapped = _wrapped(line, lines, width)
                joiner = "" if wrapped and re.search(r"@[A-Za-z0-9.-]*$", rest) else " "
                rest = joiner.join([rest, *(_norm(w.text) for w in wrapped)])
                values.append((rest, line))
                if line is not heading_line:
                    values += [
                        (_norm(o.text), o)
                        for o in _column_below(line, lines, width, 1)
                        if o not in wrapped
                    ]
            elif where in {"right", "right_ids"}:
                values += [(_norm(o.text), o) for o in _same_row_right(line, lines)]
            elif where == "below_or_right":
                values += [(_norm(o.text), o) for o in _same_row_right(line, lines)]
                values += [(_norm(o.text), o) for o in _column_below(line, lines, width, 1)]
            else:
                consumed: list[TextLine] = []
                for below in _column_below(line, lines, width):
                    if below in consumed:
                        continue
                    joined = _norm(below.text)
                    for wrap in _wrapped(below, lines, width):
                        if re.search(r"@[A-Za-z0-9.-]*$", joined):
                            joined += _norm(wrap.text)
                            consumed.append(wrap)
                    values.append((joined, below))
            for value, source in values:
                if names:
                    target.add_name(value, source.confidence)
                target.add_identifiers(value, source.confidence)
            break
    return payer, payee


def _two_column_card(
    lines: list[TextLine], width: int, height: int
) -> tuple[_Collected, _Collected]:
    """Freecharge: "payer → payee" as two columns near the top, without labels."""
    payer, payee = _Collected(), _Collected()
    top = [line for line in lines if line.y1 < height * 0.3]
    for left in top:
        name = _clean_name(left.text)
        if name is None or left.x1 >= width / 2:
            continue
        right = [
            other
            for other in _same_row_right(left, top)
            if other.x1 >= width / 2 and _clean_name(other.text) is not None
        ]
        if len(right) != 1:
            continue
        payer.add_name(left.text, left.confidence)
        payee.add_name(right[0].text, right[0].confidence)
        for column, target in ((left, payer), (right[0], payee)):
            for below in _near_below(column, top, width)[:1]:
                target.add_identifiers(_norm(below.text), below.confidence)
        break
    return payer, payee


def _settle(collected: _Collected, ambiguities: list[str], role: str) -> Party:
    def one(values: dict[str, int], what: str) -> tuple[str | None, int | None]:
        if len(values) > 1:
            ambiguities.append(f"{role}_{what}")
            return None, None
        return next(iter(values.items())) if values else (None, None)

    if len(collected.names) > 1:
        ambiguities.append(f"{role}_NAME")
        name, name_conf = None, None
    elif collected.names:
        name, name_conf = next(iter(collected.names.values()))
    else:
        name, name_conf = None, None
    vpa, vpa_conf = one(collected.vpas, "UPI_ID")
    tail, _ = one(collected.tails, "MASKED_UPI_ID")
    if vpa is not None and tail is not None and not vpa.endswith(tail):
        ambiguities.append(f"{role}_UPI_ID")
        vpa = tail = None
        vpa_conf = None
    account, account_conf = one(collected.accounts, "ACCOUNT")
    ifsc, ifsc_conf = one(collected.ifscs, "IFSC")
    identifier = [c for c in (vpa_conf, account_conf, ifsc_conf) if c is not None]
    return Party(
        name=name,
        name_confidence=name_conf,
        vpa=vpa,
        vpa_masked_tail=tail,
        account_last4=account,
        ifsc=ifsc,
        identifier_confidence=min(identifier) if identifier else None,
    )


# ---- Google Pay heading and bank line ---------------------------------------------------------

_HEADING = re.compile(r"^\W*(?P<side>TO|FROM)\s+(?P<name>[A-Za-z][A-Za-z .'-]+)$", re.IGNORECASE)


def _gpay_heading(lines: list[TextLine], height: int) -> tuple[str, TextLine] | None:
    """Google Pay's "To NAME" / "From NAME" heading above the amount."""
    for line in lines:
        if line.y1 > height * 0.3:
            break
        match = _HEADING.match(_norm(line.text))
        if match is not None and ":" not in line.text:
            return match["side"].upper(), line
    return None


_GPAY_BANK = re.compile(r"^[A-Za-z][A-Za-z .&]+\s(?P<d>[0-9]{4})$")


# ---- the receipt -----------------------------------------------------------------------------


def read_receipt(raw_lines: list[TextLine], width: int, height: int) -> UpiReceipt:
    """The UPI receipt fields from one screenshot's OCR lines. Pure and deterministic."""
    lines = sorted(
        (line for line in raw_lines if line.text.strip() and line.y1 >= height * _STATUS_BAR),
        key=lambda line: (line.y1, line.x1),
    )
    if len(lines) < 3:
        return UpiReceipt()
    ambiguities: list[str] = []
    provider = _provider(lines, height)
    heading = _gpay_heading(lines, height) if provider in {"GOOGLE_PAY", None} else None
    direction = _direction(lines, heading)
    utr, utr_conf, utr_ambiguous = _utr(lines, width)
    amount, amount_conf, amount_ambiguous = _amount(lines, width)
    found_date, month_day, found_time, dt_text, dt_conf, dt_ambiguous = _datetime(lines, width)
    status, status_conf = _status(lines)
    if provider == "FREECHARGE":
        payer_c, payee_c = _two_column_card(lines, width, height)
    else:
        payer_c, payee_c = _collect(lines, width, direction, heading[1] if heading else None)
    if heading is not None:  # the heading names the other side
        side, line = heading
        named = _HEADING.match(_norm(line.text))
        if named is not None:
            (payee_c if side == "TO" else payer_c).add_name(named["name"], line.confidence)
    if provider == "GOOGLE_PAY" and direction is not None:
        # Google Pay shows the viewer's own bank account under the amount.
        for line in lines:
            match = _GPAY_BANK.match(_norm(line.text))
            if match is not None and "BANK" in line.text.upper() and line.y1 < height * 0.6:
                own = payer_c if direction == "SENT" else payee_c
                own.accounts.setdefault(match["d"], line.confidence)
                break
    for flag, name in (
        (utr_ambiguous, "UTR"),
        (amount_ambiguous, "AMOUNT"),
        (dt_ambiguous, "DATETIME"),
    ):
        if flag:
            ambiguities.append(name)
    whole = " ".join(_norm(line.text) for line in lines)
    upi = re.search(r"\bUPI\b|@[a-z]", whole, re.IGNORECASE) is not None
    bank = re.search(r"\b(?:NEFT|RTGS|IMPS|IFSC|NET\s*BANKING)\b", whole, re.IGNORECASE) is not None
    mean = round(sum(line.confidence for line in lines) / len(lines))
    return UpiReceipt(
        provider=provider,
        direction=direction,
        amount_paise=amount,
        amount_confidence=amount_conf,
        utr=utr,
        utr_confidence=utr_conf,
        txn_date=found_date,
        month_day=month_day,
        txn_time=found_time,
        datetime_text=dt_text,
        datetime_confidence=dt_conf,
        status=status,
        status_confidence=status_conf,
        route="UPI" if upi and not bank else ("BANK" if bank and not upi else None),
        payer=_settle(payer_c, ambiguities, "PAYER"),
        payee=_settle(payee_c, ambiguities, "PAYEE"),
        mean_confidence=mean,
        ambiguities=tuple(ambiguities),
    )
