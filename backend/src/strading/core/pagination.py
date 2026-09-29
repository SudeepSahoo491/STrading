"""Opaque keyset cursors for the P7 list endpoints: ``base64url("<sort>|<key>|<id>")``.

The cursor names its sort, so a cursor from one list or ordering is refused on another. A
malformed cursor is a ``422`` validation error, never a server error.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime

from strading.core.envelope import ErrorDetail
from strading.core.errors import AppError, ErrorCode


def encode_cursor(sort: str, key: datetime | int | str, row_id: object) -> str:
    value = key.isoformat() if isinstance(key, datetime) else str(key)
    raw = f"{sort}|{value}|{row_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def invalid_cursor() -> AppError:
    return AppError(
        ErrorCode.VALIDATION_ERROR,
        details=[ErrorDetail(loc="query.cursor", type="invalid_cursor")],
    )


def decode_cursor(cursor: str, sort: str) -> tuple[str, str]:
    """Returns ``(key, row_id)`` as text; the caller parses them."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise invalid_cursor() from None
    parts = raw.split("|")
    if len(parts) != 3 or parts[0] != sort or not parts[1] or not parts[2]:
        raise invalid_cursor()
    return parts[1], parts[2]


def cursor_datetime(cursor: str, sort: str) -> tuple[datetime, str]:
    key, row_id = decode_cursor(cursor, sort)
    try:
        return datetime.fromisoformat(key), row_id
    except ValueError:
        raise invalid_cursor() from None


def cursor_int(cursor: str, sort: str) -> tuple[int, str]:
    key, row_id = decode_cursor(cursor, sort)
    if not key.isdigit():
        raise invalid_cursor()
    return int(key), row_id
