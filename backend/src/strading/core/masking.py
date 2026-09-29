"""Masking of sensitive values before anything reaches a log line (PDF §68).

Never logged in clear: OTPs, passwords, secret keys, access/refresh tokens, card data,
credentials, full phone numbers and full bank account numbers. Phone and account numbers
keep only their last four digits so support can still correlate them.

Two layers:
* ``mask_mapping`` masks structured values by *key name* (``password``, ``phone``...).
* ``mask_text`` masks free text by *pattern* (bearer tokens, JWTs, ``otp=...``, URL
  credentials, phone numbers, long digit runs, e-mail/UPI local parts).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

REDACTED = "[REDACTED]"

# Keys whose values are removed entirely.
_SECRET_KEY = re.compile(
    r"(pass(word|wd|phrase)?|pwd|secret|token|otp|authori[sz]ation|cookie|api[_-]?key|"
    r"private[_-]?key|credential|cvv|cvc|card|signature|dsn|database[_-]?url|redis[_-]?url|"
    r"(^|[_-])pin($|[_-]))",
    re.IGNORECASE,
)
# Keys whose values keep their last four digits.
_PARTIAL_KEY = re.compile(
    r"(phone|mobile|msisdn|account[_-]?(no|num|number)|acct|ifsc|vpa|upi)", re.IGNORECASE
)

_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_KEY_VALUE = re.compile(
    r"(?i)\b(pass(?:word|wd)?|pwd|secret|token|access[_-]?token|refresh[_-]?token|otp|"
    r"api[_-]?key|authorization|pin|cvv)(\"?\s*[=:]\s*\"?)([^\s\"&,;]+)"
)
# Signed storage URLs (P4): the signature and credential scope never reach a log line.
_SIGNED_URL_PARAM = re.compile(r"(?i)\b(X-Goog-(?:Signature|Credential))=([^&\s\"]+)")
_OTP_PHRASE = re.compile(r"(?i)\b(otp|pin|code)\b([^\d\n]{1,12}?)(\d{4,8})\b")
_URL_CREDENTIALS = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^:/\s@]+:)([^@\s/]+)(@)")
_EMAIL_OR_VPA = re.compile(r"(?<![\w.+-])([A-Za-z0-9])[\w.+-]*@(?=[A-Za-z])")
_PHONE_IN = re.compile(r"(?<![\w+])(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\w)")
_LONG_DIGITS = re.compile(r"(?<![\w-])\d(?:[ -]?\d){8,18}(?![\w-])")


def mask_digits(value: str, keep: int = 4) -> str:
    """Replace every digit except the last ``keep`` with ``*``; drop separators."""
    digits = re.sub(r"\D", "", value)
    if len(digits) <= keep:
        return "*" * len(digits)
    return "*" * (len(digits) - keep) + digits[-keep:]


def mask_text(text: str) -> str:
    """Mask sensitive substrings inside free text."""
    text = _BEARER.sub("Bearer " + REDACTED, text)
    text = _JWT.sub(REDACTED, text)
    text = _URL_CREDENTIALS.sub(lambda m: f"{m.group(1)}{REDACTED}{m.group(3)}", text)
    text = _KEY_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    text = _SIGNED_URL_PARAM.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _OTP_PHRASE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    text = _EMAIL_OR_VPA.sub(lambda m: f"{m.group(1)}***@", text)
    text = _PHONE_IN.sub(lambda m: mask_digits(m.group(0)), text)
    return _LONG_DIGITS.sub(lambda m: mask_digits(m.group(0)), text)


def is_secret_key(key: str) -> bool:
    """True if a value stored under ``key`` must never be logged or published."""
    return _SECRET_KEY.search(key) is not None


def mask_value(key: str, value: Any) -> Any:
    """Mask one structured value according to its key name, then its content."""
    if _SECRET_KEY.search(key):
        return REDACTED
    if isinstance(value, Mapping):
        return mask_mapping(value)
    if isinstance(value, (list, tuple)):
        return [mask_value(key, item) for item in value]
    if _PARTIAL_KEY.search(key):
        return mask_digits(str(value)) if value is not None else None
    if isinstance(value, str):
        return mask_text(value)
    return value


def mask_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    return {str(key): mask_value(str(key), value) for key, value in data.items()}


def mask_username(username: str) -> str:
    """A username shown to other users where only a hint is allowed (D-069: Level B and the
    referral confirmation screen): the first two characters, ``***`` and the last one
    (``sudeep`` → ``su***p``). Usernames have at least three characters (D-043)."""
    if len(username) <= 3:
        return f"{username[:1]}***"
    return f"{username[:2]}***{username[-1]}"
