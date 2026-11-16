"""Proof of possession of the attested device key (D-139; SECURITY_MODEL §3.1).

Every request the app makes with a session, and the sign-in and refresh calls that create or
rotate one, carries two headers:

* ``X-Device-Key``: the key ID, base64url (no padding) of SHA-256 over the key's DER
  SubjectPublicKeyInfo, as registered through ``/v1/device/register``.
* ``X-Device-Proof``: ``<unix seconds>.<jti>.<signature>`` where ``jti`` is 16 or more random
  bytes (base64url) chosen by the app and ``signature`` is ECDSA P-256 / SHA-256 (DER) over
  the canonical string

      "STrading-PoP-v1" LF method LF path LF sha256hex(body) LF timestamp LF jti LF scope

  ``scope`` is the key ID itself, which the server issued at registration (it is derived from
  the attested public key, so the client cannot choose it). The server recomputes the string
  from the request it received and checks the key against the session (bearer requests) or
  the installation (sign-in, refresh), so a proof cannot be moved to another method, path,
  body, time, key, session or installation.

The server accepts a proof once (``jti`` through the replay guard, for twice the clock window)
and only within ``clock_skew_seconds`` of its own clock. The private key never leaves the
device's TEE or StrongBox; nothing here is a secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

KEY_HEADER: Final = "X-Device-Key"
PROOF_HEADER: Final = "X-Device-Proof"
VERSION: Final = "STrading-PoP-v1"
_MAX_HEADER: Final = 512
_MIN_JTI_BYTES: Final = 16


class ProofError(Exception):
    """The proof is missing or invalid. ``reason`` is a stable, non-sensitive code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(value: str) -> bytes:
    if len(value) > _MAX_HEADER or any(c not in _B64URL_ALPHABET for c in value):
        raise ProofError("malformed_proof")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


_B64URL_ALPHABET: Final = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
)


def key_id(spki_der: bytes) -> str:
    return b64url(hashlib.sha256(spki_der).digest())


def canonical(
    *, method: str, path: str, body: bytes, timestamp: int, jti: str, scope: str
) -> bytes:
    body_digest = hashlib.sha256(body).hexdigest()
    return "\n".join(
        [VERSION, method.upper(), path, body_digest, str(timestamp), jti, scope]
    ).encode("utf-8")


@dataclass(frozen=True, slots=True)
class Proof:
    key_id: str
    timestamp: int
    jti: str
    signature: bytes

    @property
    def replay_marker(self) -> str:
        return f"{self.key_id}:{self.jti}"


def parse_proof(key_header: str | None, proof_header: str | None) -> Proof:
    if not key_header or not proof_header:
        raise ProofError("proof_missing")
    if len(key_header) > _MAX_HEADER or len(proof_header) > 2 * _MAX_HEADER:
        raise ProofError("malformed_proof")
    try:
        if len(b64url_decode(key_header)) != hashlib.sha256().digest_size:
            raise ProofError("malformed_proof")
        timestamp_text, jti, signature_text = proof_header.split(".")
        timestamp = int(timestamp_text)
        if timestamp < 0 or len(b64url_decode(jti)) < _MIN_JTI_BYTES:
            raise ProofError("malformed_proof")
        signature = b64url_decode(signature_text)
    except (ValueError, TypeError) as exc:
        raise ProofError("malformed_proof") from exc
    return Proof(key_id=key_header, timestamp=timestamp, jti=jti, signature=signature)


def verify_proof(
    proof: Proof,
    *,
    spki_der: bytes,
    method: str,
    path: str,
    body: bytes,
    scope: str,
    now: datetime,
    clock_skew_seconds: int,
) -> None:
    """Check the proof against the registered key and the request; raise :class:`ProofError`."""
    if not hmac.compare_digest(proof.key_id, key_id(spki_der)):
        raise ProofError("key_mismatch")
    if abs(int(now.astimezone(UTC).timestamp()) - proof.timestamp) > clock_skew_seconds:
        raise ProofError("proof_expired")
    public_key = serialization.load_der_public_key(spki_der)
    if not isinstance(public_key, ec.EllipticCurvePublicKey):
        raise ProofError("unsupported_key")
    message = canonical(
        method=method, path=path, body=body, timestamp=proof.timestamp, jti=proof.jti, scope=scope
    )
    try:
        public_key.verify(proof.signature, message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise ProofError("bad_signature") from exc
    except ValueError as exc:  # a signature that is not DER at all
        raise ProofError("malformed_proof") from exc
