"""Backend-issued credentials (D-005, D-042).

* **Access token:** a JWT signed with ES256 (ECDSA P-256), valid for about 10 minutes. It
  carries only the user's public ID (``sub``) and the session's public ID (``sid``). Roles,
  capabilities and session state are loaded from the database on every request, so a
  revoked session stops working immediately. In the cloud the key moves to Cloud KMS (P12);
  locally and in tests it is a PEM key from settings.
* **Opaque secrets** (refresh token, login nonce, sign-up ticket): 256 random bits with a
  type prefix. Only their SHA-256 hash is stored. Plain SHA-256 is enough because the
  secrets are high-entropy random values, not passwords.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ACCESS_TOKEN_TYPE: Final = "at+jwt"  # noqa: S105 - JWT "typ" label, not a secret
ISSUER: Final = "strading-api"
AUDIENCE: Final = "strading-consumer"
_ALGORITHM: Final = "ES256"
_LEEWAY_SECONDS: Final = 5

REFRESH_TOKEN_PREFIX: Final = "rt_"  # noqa: S105 - type prefix, not a secret
LOGIN_NONCE_PREFIX: Final = "ln_"
SIGNUP_TICKET_PREFIX: Final = "st_"
MAX_SECRET_LENGTH: Final = 128


class InvalidAccessTokenError(Exception):
    """The access token is malformed, forged, expired or of the wrong type."""


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_public_id: str
    session_public_id: str


def new_secret(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_secret(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def load_signing_key(pem: str) -> ec.EllipticCurvePrivateKey:
    if "\n" not in pem and "\\n" in pem:
        pem = pem.replace("\\n", "\n")  # one-line form from .env files
    try:
        key = serialization.load_pem_private_key(pem.encode("ascii"), password=None)
    except (ValueError, TypeError):
        raise ValueError("The access-token signing key is not a valid PEM private key.") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise ValueError("The access-token signing key must be an EC P-256 private key.")
    return key


def generate_signing_key_pem() -> str:
    """A new P-256 key in PEM form (local tooling and tests only)."""
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


class AccessTokenIssuer:
    def __init__(self, private_key: ec.EllipticCurvePrivateKey, *, ttl: timedelta) -> None:
        self._private_key = private_key
        self._public_key = private_key.public_key()
        self.ttl = ttl
        der = self._public_key.public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        digest = hashlib.sha256(der).digest()
        self.key_id = base64.urlsafe_b64encode(digest[:12]).decode("ascii").rstrip("=")

    def issue(self, claims: AccessClaims, *, now: datetime) -> str:
        payload = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": claims.user_public_id,
            "sid": claims.session_public_id,
            "iat": int(now.timestamp()),
            "exp": int((now + self.ttl).timestamp()),
            "jti": secrets.token_urlsafe(12),
        }
        headers = {"kid": self.key_id, "typ": ACCESS_TOKEN_TYPE}
        return jwt.encode(payload, self._private_key, algorithm=_ALGORITHM, headers=headers)

    def verify(self, token: str) -> AccessClaims:
        """Validate signature, algorithm, type, issuer, audience and expiry."""
        try:
            header = jwt.get_unverified_header(token)
            if header.get("typ") != ACCESS_TOKEN_TYPE or header.get("kid") != self.key_id:
                raise InvalidAccessTokenError("Unexpected token type or key.")
            payload = jwt.decode(
                token,
                self._public_key,
                algorithms=[_ALGORITHM],
                audience=AUDIENCE,
                issuer=ISSUER,
                leeway=_LEEWAY_SECONDS,
                options={"require": ["iss", "aud", "sub", "sid", "iat", "exp", "jti"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidAccessTokenError("Invalid access token.") from exc
        subject, session = payload.get("sub"), payload.get("sid")
        if not isinstance(subject, str) or not isinstance(session, str):
            raise InvalidAccessTokenError("Invalid access token claims.")
        return AccessClaims(user_public_id=subject, session_public_id=session)
