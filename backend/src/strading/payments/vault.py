"""Protection of sellers' payment details at rest (PDF §88: "Sensitive bank information must be
encrypted and access-controlled"; D-062 item 2).

* Bank account numbers and UPI IDs are stored only as AES-256-GCM ciphertext (random 96-bit
  nonce). The associated data binds a ciphertext to its **field type**, not to one table, so
  the frozen per-order instruction can carry a byte-for-byte copy of the destination's
  ciphertext (§13: the order's instruction is a snapshot).
* A keyed HMAC of the canonical details (``BANK|IFSC|ACCOUNT`` or ``UPI|vpa``) detects the
  same account or UPI ID saved twice by one seller, or shared between accounts (a §40, §41
  related-account signal), without storing the value in the clear.
* Only the last four digits of an account and a masked UPI ID are ever shown or logged.

The keys are separate from the phone keys (D-027) and arrive as secrets: a local-only volume
in development, Secret Manager and KMS in the cloud (P12). Each value records its key version.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Final, Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from strading.auth.phone import KEY_BYTES, NONCE_BYTES, decode_key, generate_key

DATA_KEY_VERSION: Final = 1
HMAC_KEY_VERSION: Final = 1
Field = Literal["account_number", "upi_vpa"]
_AAD: Final[dict[Field, bytes]] = {
    "account_number": b"strading:payment-data:account_number:v1",
    "upi_vpa": b"strading:payment-data:upi_vpa:v1",
}

IFSC_PATTERN: Final = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
ACCOUNT_PATTERN: Final = re.compile(r"^[0-9]{9,18}$")
# NPCI handles: a local part and a PSP handle, letters, digits, dots, dashes, underscores.
VPA_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9._-]{1,255}@[a-z][a-z0-9.-]{1,63}$")
NAME_PATTERN: Final = re.compile(r"^[A-Za-z][A-Za-z .'-]{0,99}$")

__all__ = ["decode_key", "generate_key"]


class InvalidPaymentDetails(ValueError):  # noqa: N818 - a validation outcome, not a failure
    """The payment details are malformed. The message names the field, never the value."""


def normalize_ifsc(raw: str) -> str:
    value = raw.strip().upper()
    if not IFSC_PATTERN.fullmatch(value):
        raise InvalidPaymentDetails("ifsc")
    return value


def normalize_account_number(raw: str) -> str:
    value = re.sub(r"[\s-]", "", raw)
    if not ACCOUNT_PATTERN.fullmatch(value):
        raise InvalidPaymentDetails("account_number")
    return value


def normalize_vpa(raw: str) -> str:
    value = raw.strip().lower()
    if not VPA_PATTERN.fullmatch(value):
        raise InvalidPaymentDetails("upi_vpa")
    return value


def normalize_beneficiary(raw: str) -> str:
    value = " ".join(raw.split())
    if not NAME_PATTERN.fullmatch(value):
        raise InvalidPaymentDetails("beneficiary_name")
    return value


def mask_vpa(vpa: str) -> str:
    """``rahul.sharma@okaxis`` → ``ra***@okaxis``."""
    local, _, handle = vpa.partition("@")
    return f"{local[:2]}***@{handle}"


@dataclass(frozen=True, slots=True)
class SealedValue:
    ciphertext: bytes
    key_version: int


class PaymentDataVault:
    def __init__(self, *, encryption_key: bytes, hmac_key: bytes) -> None:
        if len(encryption_key) != KEY_BYTES or len(hmac_key) != KEY_BYTES:
            raise ValueError("Payment data keys must be 32 bytes.")
        if hmac.compare_digest(encryption_key, hmac_key):
            raise ValueError("The payment encryption and HMAC keys must differ.")
        self._aead = AESGCM(encryption_key)
        self._hmac_key = hmac_key

    def seal(self, field: Field, value: str) -> SealedValue:
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, value.encode("utf-8"), _AAD[field])
        return SealedValue(nonce + ciphertext, DATA_KEY_VERSION)

    def reveal(self, field: Field, sealed: bytes, key_version: int) -> str:
        """Decrypt a stored value. Only the buyer's own active instruction reveals it."""
        if key_version != DATA_KEY_VERSION:
            raise ValueError("Unknown payment data key version.")
        nonce, ciphertext = sealed[:NONCE_BYTES], sealed[NONCE_BYTES:]
        return self._aead.decrypt(nonce, ciphertext, _AAD[field]).decode("utf-8")

    def reveal_or_none(self, field: Field, sealed: bytes, key_version: int) -> str | None:
        """``reveal``, or ``None`` when the value cannot be opened with these keys (the caller
        then shows the masked value only)."""
        try:
            return self.reveal(field, sealed, key_version)
        except (ValueError, InvalidTag):
            return None

    def destination_hash(self, canonical: str) -> bytes:
        return hmac.new(self._hmac_key, canonical.encode("utf-8"), hashlib.sha256).digest()


def build_vault(
    encryption_key: str | None, hmac_key: str | None, *, generate_for_tests: bool
) -> PaymentDataVault | None:
    """The vault, or ``None`` when the keys are missing or invalid (the endpoints then fail
    closed with ``503``). Test runs may omit the keys: random ones are generated."""
    if encryption_key is None and hmac_key is None and generate_for_tests:
        encryption_key, hmac_key = generate_key(), generate_key()
    if encryption_key is None or hmac_key is None:
        return None
    try:
        return PaymentDataVault(
            encryption_key=decode_key(encryption_key, name="STRADING_PAYMENT_DATA_ENCRYPTION_KEY"),
            hmac_key=decode_key(hmac_key, name="STRADING_PAYMENT_DATA_HMAC_KEY"),
        )
    except ValueError:
        return None
