"""Identifier generation.

Request IDs are ``REQ-`` + a ULID (48-bit millisecond timestamp + 80 random bits, Crockford
Base32). They are time-ordered for log searching and not guessable. Public business IDs
(D-023) arrive with the features that need them.
"""

from __future__ import annotations

import secrets
import time

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_LENGTH = 26
_TIMESTAMP_MASK = (1 << 48) - 1

REQUEST_ID_PREFIX = "REQ-"
REQUEST_ID_PATTERN = r"^REQ-[0-9A-HJKMNP-TV-Z]{26}$"


def new_ulid() -> str:
    timestamp_ms = time.time_ns() // 1_000_000 & _TIMESTAMP_MASK
    value = (timestamp_ms << 80) | int.from_bytes(secrets.token_bytes(10), "big")
    chars = []
    for _ in range(_ULID_LENGTH):
        chars.append(CROCKFORD_ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_request_id() -> str:
    return f"{REQUEST_ID_PREFIX}{new_ulid()}"
