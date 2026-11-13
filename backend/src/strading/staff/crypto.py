"""Cryptographic building blocks for staff identity (§3, §36; owner D-082; engineering D-087).

* **Opaque tokens** (sessions, CSRF, verification flows, bootstrap, invitations, recovery):
  256 random bits, shown once; only their SHA-256 is stored, so a database leak reveals none.
* **Passwords**: Argon2id (``argon2-cffi``), never stored or logged in plain text. Hashing runs
  off the event loop. An unknown username is checked against a dummy hash, so the answer takes
  the same time either way.
* **Authenticator secrets**: AES-256-GCM with a purpose-bound associated data and a key version,
  like the phone vault (D-027). The key is a secret setting (KMS in P12).
* **TOTP** (RFC 6238): HMAC-SHA1, 6 digits, 30-second steps, one step of clock drift either
  way. A code is accepted only for a step later than the last accepted one, so a code can never
  be replayed (not even within its own 30 seconds).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime
from functools import lru_cache
from typing import Final
from urllib.parse import quote

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from strading.auth.phone import KEY_BYTES, NONCE_BYTES

TOKEN_BYTES: Final = 32
SECRET_KEY_VERSION: Final = 1
_TOTP_AAD: Final = b"strading:core.admin_totp:v1"
TOTP_DIGITS: Final = 6
TOTP_STEP_SECONDS: Final = 30
TOTP_DRIFT_STEPS: Final = 1
TOTP_SECRET_BYTES: Final = 20
TOTP_ISSUER: Final = "STrading Admin"
PASSWORD_MIN_LENGTH: Final = 12
PASSWORD_MAX_LENGTH: Final = 128


# ---- opaque tokens --------------------------------------------------------------------------
def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def tokens_match(token: str, expected_hash: bytes) -> bool:
    return hmac.compare_digest(token_hash(token), expected_hash)


# ---- passwords ------------------------------------------------------------------------------
# OWASP's Argon2id baseline or stronger: 64 MiB, 3 passes, 2 lanes.
_HASHER: Final = PasswordHasher(
    time_cost=3, memory_cost=64 * 1024, parallelism=2, hash_len=32, salt_len=16, type=Type.ID
)


class PasswordPolicyError(ValueError):
    """The new password does not meet the policy. The message is safe to show."""


def validate_new_password(password: str, *, username: str) -> str:
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise PasswordPolicyError(
            f"A password has {PASSWORD_MIN_LENGTH} to {PASSWORD_MAX_LENGTH} characters."
        )
    if password.strip() != password or not password.isprintable():
        raise PasswordPolicyError("A password has no leading or trailing spaces or controls.")
    if username and username.casefold() in password.casefold():
        raise PasswordPolicyError("A password must not contain the username.")
    if len(set(password)) < 6:
        raise PasswordPolicyError("A password needs more different characters.")
    return password


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_HASHER.hash, password)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return _HASHER.hash(secrets.token_urlsafe(16))


def _verify(stored_hash: str | None, password: str) -> bool:
    try:
        return _HASHER.verify(stored_hash or _dummy_hash(), password) and stored_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


async def verify_password(stored_hash: str | None, password: str) -> bool:
    """``True`` only for the right password. ``None`` (no such account) costs the same time."""
    return await asyncio.to_thread(_verify, stored_hash, password)


# ---- authenticator secrets ------------------------------------------------------------------
class StaffSecretVault:
    def __init__(self, key: bytes) -> None:
        if len(key) != KEY_BYTES:
            raise ValueError("The staff secret key must be 32 bytes.")
        self._aead = AESGCM(key)
        # A separate key for CSRF tokens, derived so the two uses never share a key.
        self._csrf_key = hmac.new(key, b"strading:admin-csrf:v1", hashlib.sha256).digest()

    def csrf_token(self, session_token: str) -> str:
        """The session's CSRF token: derived from the session token, so the admin web can get
        it again after a reload (only its hash is stored)."""
        mac = hmac.new(self._csrf_key, token_hash(session_token), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")

    def seal(self, secret: bytes) -> bytes:
        nonce = secrets.token_bytes(NONCE_BYTES)
        return nonce + self._aead.encrypt(nonce, secret, _TOTP_AAD)

    def open(self, sealed: bytes, key_version: int) -> bytes:
        if key_version != SECRET_KEY_VERSION:
            raise ValueError("Unknown staff secret key version.")
        try:
            return self._aead.decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], _TOTP_AAD)
        except InvalidTag:
            raise ValueError("The staff secret could not be decrypted.") from None


# ---- TOTP (RFC 6238) ------------------------------------------------------------------------
def new_totp_secret() -> bytes:
    return secrets.token_bytes(TOTP_SECRET_BYTES)


def totp_secret_text(secret: bytes) -> str:
    """The Base32 form authenticator apps accept (no padding)."""
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def totp_step(moment: datetime) -> int:
    return int(moment.timestamp()) // TOTP_STEP_SECONDS


def totp_code(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def verify_totp(secret: bytes, code: str, *, now: datetime, last_used_step: int) -> int | None:
    """The accepted time step, or ``None``. Only steps after ``last_used_step`` count."""
    code = code.strip()
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    current = totp_step(now)
    matched: int | None = None
    for step in range(current - TOTP_DRIFT_STEPS, current + TOTP_DRIFT_STEPS + 1):
        # Compare every candidate (constant work), keep the latest match.
        if hmac.compare_digest(totp_code(secret, step), code) and step > last_used_step:
            matched = step
    return matched


def provisioning_uri(secret: bytes, *, account: str) -> str:
    """The ``otpauth://`` URI an authenticator app scans (shown once, at enrolment)."""
    label = quote(f"{TOTP_ISSUER}:{account}")
    return (
        f"otpauth://totp/{label}?secret={totp_secret_text(secret)}"
        f"&issuer={quote(TOTP_ISSUER)}&algorithm=SHA1&digits={TOTP_DIGITS}"
        f"&period={TOTP_STEP_SECONDS}"
    )
