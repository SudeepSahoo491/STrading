"""Phone numbers: normalization and protection at rest (PDF §3, D-027, A-001).

* ``normalize_phone`` turns user input into E.164 with libphonenumber. Numbers outside the
  allowed regions (India only by default, A-001) are rejected, so ``+91 98765 43210``,
  ``098765 43210`` and ``9876543210`` all become ``+919876543210`` and hash identically.
* ``PhoneVault`` stores a phone three ways, never in plaintext:
  - ``phone_encrypted``: AES-256-GCM with a random 96-bit nonce, bound to its purpose with
    associated data, so a ciphertext cannot be moved to another column;
  - ``phone_lookup_hash``: HMAC-SHA256 over the E.164 string, the unique key (§3);
  - ``phone_last4``: the last four digits, for display only.

Keys arrive as secrets (base64 of 32 random bytes). In the cloud the AES key is a data key
wrapped by Cloud KMS and the HMAC key lives in Secret Manager (P12). Each stored value
records its key version so keys can be rotated later.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Final

import phonenumbers
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES: Final = 32
NONCE_BYTES: Final = 12
ENCRYPTION_KEY_VERSION: Final = 1
HMAC_KEY_VERSION: Final = 1
_PHONE_AAD: Final = b"strading:core.users.phone:v1"


class InvalidPhoneError(ValueError):
    """The input is not a valid phone number in an allowed region."""


def normalize_phone(raw: str, *, default_region: str, allowed_regions: frozenset[str]) -> str:
    """E.164 form of ``raw``, or ``InvalidPhoneError``. Never echoes the input."""
    if len(raw) > 32:
        raise InvalidPhoneError("Phone number is too long.")
    try:
        parsed = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        raise InvalidPhoneError("Phone number could not be parsed.") from None
    if not phonenumbers.is_valid_number(parsed):
        raise InvalidPhoneError("Phone number is not valid.")
    if phonenumbers.region_code_for_number(parsed) not in allowed_regions:
        raise InvalidPhoneError("Phone numbers from this region are not supported.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def decode_key(encoded: str, *, name: str) -> bytes:
    """Decode a base64 secret and check its length. The value is never included in errors."""
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{name} is not valid base64.") from None
    if len(key) != KEY_BYTES:
        raise ValueError(f"{name} must decode to exactly {KEY_BYTES} bytes.")
    return key


def generate_key() -> str:
    """A new random key in the settings format (used by local tooling and tests)."""
    return base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii")


@dataclass(frozen=True, slots=True)
class ProtectedPhone:
    encrypted: bytes
    key_version: int
    lookup_hash: bytes
    hmac_key_version: int
    last4: str


class PhoneVault:
    def __init__(self, *, encryption_key: bytes, hmac_key: bytes) -> None:
        if len(encryption_key) != KEY_BYTES or len(hmac_key) != KEY_BYTES:
            raise ValueError("Phone keys must be 32 bytes.")
        if hmac.compare_digest(encryption_key, hmac_key):
            raise ValueError("The phone encryption and HMAC keys must differ.")
        self._aead = AESGCM(encryption_key)
        self._hmac_key = hmac_key

    def lookup_hash(self, e164: str) -> bytes:
        return hmac.new(self._hmac_key, e164.encode("ascii"), hashlib.sha256).digest()

    def protect(self, e164: str) -> ProtectedPhone:
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, e164.encode("ascii"), _PHONE_AAD)
        return ProtectedPhone(
            encrypted=nonce + ciphertext,
            key_version=ENCRYPTION_KEY_VERSION,
            lookup_hash=self.lookup_hash(e164),
            hmac_key_version=HMAC_KEY_VERSION,
            last4=e164[-4:],
        )

    def reveal(self, encrypted: bytes, key_version: int) -> str:
        """Decrypt a stored phone. Only small, audited service functions may call this."""
        if key_version != ENCRYPTION_KEY_VERSION:
            raise ValueError("Unknown phone key version.")
        nonce, ciphertext = encrypted[:NONCE_BYTES], encrypted[NONCE_BYTES:]
        return self._aead.decrypt(nonce, ciphertext, _PHONE_AAD).decode("ascii")
