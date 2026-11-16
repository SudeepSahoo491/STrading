"""Proof of possession of the device key (D-139): signing, verifying, binding and parsing."""

from __future__ import annotations

import base64
import os
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from strading.auth.device_proof import (
    Proof,
    ProofError,
    b64url,
    canonical,
    key_id,
    parse_proof,
    verify_proof,
)

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
KEY = ec.generate_private_key(ec.SECP256R1())
SPKI = KEY.public_key().public_bytes(
    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
)
KID = key_id(SPKI)


def sign(
    *,
    method: str = "POST",
    path: str = "/v1/auth/verify",
    body: bytes = b'{"x":1}',
    timestamp: int | None = None,
    jti: str | None = None,
    scope: str = KID,
    key: ec.EllipticCurvePrivateKey = KEY,
) -> tuple[str, str]:
    """The headers the app sends: (X-Device-Key, X-Device-Proof)."""
    ts = int(NOW.timestamp()) if timestamp is None else timestamp
    jti = jti or b64url(os.urandom(16))
    message = canonical(method=method, path=path, body=body, timestamp=ts, jti=jti, scope=scope)
    signature = key.sign(message, ec.ECDSA(hashes.SHA256()))
    return KID, f"{ts}.{jti}.{b64url(signature)}"


def check(
    proof: Proof,
    *,
    method: str = "POST",
    path: str = "/v1/auth/verify",
    body: bytes = b'{"x":1}',
    now: datetime = NOW,
) -> None:
    verify_proof(
        proof,
        spki_der=SPKI,
        method=method,
        path=path,
        body=body,
        scope=KID,
        now=now,
        clock_skew_seconds=60,
    )


def test_a_fresh_proof_over_the_same_request_verifies() -> None:
    check(parse_proof(*sign()))
    check(
        parse_proof(*sign(method="get", path="/v1/me", body=b"")),
        method="GET",
        path="/v1/me",
        body=b"",
    )


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"method": "GET"}, "bad_signature"),
        ({"path": "/v1/other"}, "bad_signature"),
        ({"body": b'{"x":2}'}, "bad_signature"),
        ({"now": NOW + timedelta(seconds=61)}, "proof_expired"),
        ({"now": NOW - timedelta(seconds=61)}, "proof_expired"),
    ],
)
def test_a_proof_cannot_be_moved_to_another_request_or_time(
    kwargs: dict[str, object], reason: str
) -> None:
    with pytest.raises(ProofError) as refused:
        check(parse_proof(*sign()), **kwargs)  # type: ignore[arg-type]
    assert refused.value.reason == reason


def test_a_proof_signed_for_another_key_id_or_by_another_key_fails() -> None:
    with pytest.raises(ProofError, match="bad_signature"):
        check(parse_proof(*sign(scope="other-key")))
    other = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(ProofError, match="bad_signature"):
        check(parse_proof(*sign(key=other)))
    proof = parse_proof(*sign())
    with pytest.raises(ProofError, match="key_mismatch"):
        verify_proof(
            Proof(
                key_id="A" * 43, timestamp=proof.timestamp, jti=proof.jti, signature=proof.signature
            ),
            spki_der=SPKI,
            method="POST",
            path="/v1/auth/verify",
            body=b'{"x":1}',
            scope=KID,
            now=NOW,
            clock_skew_seconds=60,
        )


@pytest.mark.parametrize(
    ("key_header", "proof_header", "reason"),
    [
        (None, None, "proof_missing"),
        (KID, None, "proof_missing"),
        ("not base64!", "1.2.3", "malformed_proof"),
        (KID, "1.2", "malformed_proof"),
        (KID, "x.y.z", "malformed_proof"),
        (KID, f"1.{b64url(b'short')}.{b64url(b'sig')}", "malformed_proof"),  # jti < 16 bytes
        ("A" * 600, "1.2.3", "malformed_proof"),
        (b64url(b"\x00" * 31), f"1.{b64url(b'0' * 16)}.{b64url(b'sig')}", "malformed_proof"),
    ],
)
def test_malformed_headers_are_refused_before_any_lookup(
    key_header: str | None, proof_header: str | None, reason: str
) -> None:
    with pytest.raises(ProofError) as refused:
        parse_proof(key_header, proof_header)
    assert refused.value.reason == reason


def test_a_signature_that_is_not_der_is_malformed_not_a_crash() -> None:
    kid, header = sign()
    ts, jti, _ = header.split(".")
    with pytest.raises(ProofError, match=r"bad_signature|malformed_proof"):
        check(parse_proof(kid, f"{ts}.{jti}.{b64url(b'not-der')}"))


def test_key_ids_are_base64url_sha256_of_the_spki() -> None:
    assert len(base64.urlsafe_b64decode(KID + "=")) == 32
    assert key_id(SPKI) == KID
