"""Identifier generation (D-023).

* **Internal primary keys:** UUIDv7 (RFC 9562): 48-bit millisecond timestamp + random bits.
  Time-ordered, so B-tree indexes stay compact. Never needed by clients.
* **Public IDs:** ``PREFIX-`` + 12 random Crockford Base32 characters (60 random bits), e.g.
  ``ORD-7F42K91QXM3A``. Non-sequential, so they cannot be enumerated. Uniqueness is enforced
  by a unique index on each table; callers retry on the (astronomically rare) collision.
* **Correlation IDs:** ``REQ-`` + ULID for HTTP requests; ``JOB-`` + ULID for work that does
  not start from an HTTP request (outbox dispatcher, workers, timers).
"""

from __future__ import annotations

import re
import secrets
import threading
import time
import uuid
from typing import Final

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_LENGTH = 26
_TIMESTAMP_MASK = (1 << 48) - 1

REQUEST_ID_PREFIX = "REQ-"
JOB_ID_PREFIX = "JOB-"
REQUEST_ID_PATTERN = r"^REQ-[0-9A-HJKMNP-TV-Z]{26}$"
CORRELATION_ID_PATTERN = r"^(REQ|JOB)-[0-9A-HJKMNP-TV-Z]{26}$"

PUBLIC_ID_RANDOM_LENGTH = 12

# Registered public-ID prefixes (D-023, DATABASE_MODEL §1). Add new ones here, never reuse.
PUBLIC_ID_PREFIXES: Final[frozenset[str]] = frozenset(
    {
        "USR",
        "ORD",
        "LIC",
        "LOT",
        "TKT",
        "ADJ",
        "CASE",
        "REF",
        "PRD",
        "LST",
        "EVT",
        "SES",
        "UPL",
        "VER",
        "EVD",  # P4: uploads, product versions, rights evidence (D-047)
        "DST",  # P6: payment destinations (D-062)
        "PAY",  # P6: verified payments (§56)
        "EVS",  # P6: payment evidence submissions (§16, §17)
        "STL",  # P6: seller settlements (§18, D-061)
        "RWD",  # P6: reward ledger entries (§53)
        "COM",  # P7: referral commissions (§21)
        "PRM",  # P7: first-1000 promotional grants (D-070)
        "CSN",  # P7: Owned Things content sessions (§30, D-071)
        "CRT",  # P7: licence-certificate access grants (D-072)
        "FUI",  # P8: false-UTR incidents (D-076)
        "PEN",  # P8: account penalty entries (D-076)
        "RPT",  # P8: product reports (§11, §33)
        "MSG",  # P9: support messages (§32)
        "ATT",  # P9: support and report attachments (D-078)
        "NTF",  # P9: Message Box notifications (§80)
        "ALR",  # P9: targeted admin alerts (D-078)
        "BRD",  # P9: broadcast announcements (D-078)
        "RFD",  # P9: refund cases (§64, D-078)
        "HLD",  # P9: seller holds (D-078)
        "RFE",  # P9: refund evidence (§64)
        "OBL",  # P9: seller refund obligations (D-078)
        "REV",  # P9: product reviews (§74)
        "RMC",  # P9: referral milestone claims (D-080 item 8)
        "OVR",  # P9: secret SUPER_ADMIN capacity overrides (D-080 item 3)
        "STF",  # P10: staff accounts (D-082, D-083)
        "ASN",  # P10: admin sessions (D-083 item 3)
        "INV",  # P10: ADMIN invitations (D-012, D-083 item 1)
        "ARC",  # P10: Super Admin recovery requests (D-082 item 3)
        "ADV",  # P11A: Android Super Admin devices (D-106)
        "RWO",  # P10: reward-rate overrides (D-085)
    }
)
_PUBLIC_ID = re.compile(r"^([A-Z]{3,4})-([0-9A-HJKMNP-TV-Z]{12})$")
# Crockford decoding aliases: humans may type O for 0 and I/L for 1.
_CROCKFORD_ALIASES = str.maketrans({"O": "0", "I": "1", "L": "1"})


def _crockford(value: int, length: int) -> str:
    chars = []
    for _ in range(length):
        chars.append(CROCKFORD_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_ulid() -> str:
    timestamp_ms = time.time_ns() // 1_000_000 & _TIMESTAMP_MASK
    value = (timestamp_ms << 80) | int.from_bytes(secrets.token_bytes(10), "big")
    return _crockford(value, _ULID_LENGTH)


def new_request_id() -> str:
    return f"{REQUEST_ID_PREFIX}{new_ulid()}"


def new_job_id() -> str:
    return f"{JOB_ID_PREFIX}{new_ulid()}"


_uuid7_lock = threading.Lock()
_uuid7_last_ms = 0
_uuid7_counter = 0


def uuid7() -> uuid.UUID:
    """RFC 9562 UUID version 7 (Python 3.12 has no ``uuid.uuid7``).

    Strictly increasing within a process: the 12-bit ``rand_a`` field is a counter that is
    re-seeded randomly each millisecond (RFC 9562 §6.2, method 1). If it overflows within one
    millisecond, the timestamp is advanced by 1 ms. The other 62 bits stay random.
    """
    global _uuid7_last_ms, _uuid7_counter  # noqa: PLW0603 - process-wide monotonic state
    with _uuid7_lock:
        timestamp_ms = time.time_ns() // 1_000_000 & _TIMESTAMP_MASK
        if timestamp_ms > _uuid7_last_ms:
            _uuid7_last_ms = timestamp_ms
            _uuid7_counter = secrets.randbelow(0x800)  # leave headroom for increments
        else:
            _uuid7_counter += 1
            if _uuid7_counter > 0xFFF:
                _uuid7_last_ms += 1
                _uuid7_counter = 0
        timestamp_ms, counter = _uuid7_last_ms, _uuid7_counter
    rand_b = int.from_bytes(secrets.token_bytes(8), "big") & ((1 << 62) - 1)
    value = (timestamp_ms << 80) | (0x7 << 76) | (counter << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)


def new_public_id(prefix: str) -> str:
    if prefix not in PUBLIC_ID_PREFIXES:
        raise ValueError(f"Unregistered public ID prefix: {prefix!r}")
    random_value = int.from_bytes(secrets.token_bytes(8), "big") >> 4  # 60 bits
    return f"{prefix}-{_crockford(random_value, PUBLIC_ID_RANDOM_LENGTH)}"


def normalize_public_id(raw: str, *, expected_prefix: str | None = None) -> str:
    """Canonical form of a user-typed public ID, or ``ValueError`` if malformed."""
    candidate = raw.strip().upper()
    prefix, _, body = candidate.partition("-")
    candidate = f"{prefix}-{body.translate(_CROCKFORD_ALIASES)}"
    match = _PUBLIC_ID.fullmatch(candidate)
    if match is None or match.group(1) not in PUBLIC_ID_PREFIXES:
        raise ValueError("Malformed public ID.")
    if expected_prefix is not None and match.group(1) != expected_prefix:
        raise ValueError("Public ID has the wrong type.")
    return candidate
