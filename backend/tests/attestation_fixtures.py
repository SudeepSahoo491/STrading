"""Synthetic Android Key Attestation chains for tests (D-139).

A TEST root stands in for Google's (the verifier pins roots by public key, so a test policy
pins this one). The ``KeyDescription`` extension is built byte-for-byte like the real schema
(``source.android.com/docs/security/features/keystore/attestation#schema``); only the fields
the policy reads are varied. Real-device chains need the owner's supervised phone test.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pyasn1.codec.der.encoder import encode
from pyasn1.type import univ

from strading.auth.key_attestation import (
    ATTESTATION_OID,
    PROVISIONING_INFO_OID,
    Policy,
    SecurityLevel,
    signing_cert_sha256_from_fingerprint,
    spki_der,
)

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
PACKAGE = "com.strading.app"
# The owner's customer release certificate SHA-256 (a public fingerprint, D-089 keystore).
RELEASE_FINGERPRINT = (
    "D3:E2:B5:8E:35:3C:44:0C:FD:01:F2:4E:56:9B:E8:EE:"
    "05:54:75:68:CE:4C:E3:74:00:B8:96:18:26:E0:5C:AA"
)
RELEASE_SHA256 = signing_cert_sha256_from_fingerprint(RELEASE_FINGERPRINT)
CHALLENGE = hashlib.sha256(b"server-issued, single-use challenge").digest()


# ---- DER helpers for the KeyDescription ---------------------------------------------------
def _length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _explicit(number: int, inner: bytes) -> bytes:
    if number < 31:
        head = bytes([0xA0 | number])
    else:
        digits: list[int] = []
        value = number
        while True:
            digits.insert(0, value & 0x7F)
            value >>= 7
            if not value:
                break
        head = bytes([0xBF]) + bytes([d | 0x80 for d in digits[:-1]] + [digits[-1]])
    return head + _length(len(inner)) + inner


def _sequence(*parts: bytes) -> bytes:
    body = b"".join(parts)
    return b"\x30" + _length(len(body)) + body


def _set(*parts: bytes) -> bytes:
    body = b"".join(sorted(parts))
    return b"\x31" + _length(len(body)) + body


@dataclass
class Device:
    attestation_level: int = SecurityLevel.TRUSTED_ENVIRONMENT
    keymint_level: int = SecurityLevel.TRUSTED_ENVIRONMENT
    challenge: bytes = CHALLENGE
    locked: bool = True
    boot_state: int = 0  # Verified
    packages: tuple[str, ...] = (PACKAGE,)
    digests: tuple[bytes, ...] = (RELEASE_SHA256,)
    os_patch: int | None = 202610
    extra_hw: dict[int, bytes] = field(default_factory=dict)

    def key_description(self) -> bytes:
        root_of_trust = _sequence(
            encode(univ.OctetString(b"\x11" * 32)),
            encode(univ.Boolean(self.locked)),
            encode(univ.Enumerated(self.boot_state)),
            encode(univ.OctetString(b"\x22" * 32)),
        )
        app_id = _sequence(
            _set(
                *(
                    _sequence(encode(univ.OctetString(p.encode())), encode(univ.Integer(1)))
                    for p in self.packages
                )
            ),
            _set(*(encode(univ.OctetString(d)) for d in self.digests)),
        )
        software = _sequence(
            _explicit(701, encode(univ.Integer(1_763_200_000_000))),  # creationDateTime
            _explicit(709, encode(univ.OctetString(app_id))),
        )
        hardware_parts = [
            _explicit(1, _set(encode(univ.Integer(2)))),  # purpose SIGN
            _explicit(2, encode(univ.Integer(3))),  # algorithm EC
            _explicit(704, root_of_trust),
            _explicit(705, encode(univ.Integer(150000))),
        ]
        if self.os_patch is not None:
            hardware_parts.append(_explicit(706, encode(univ.Integer(self.os_patch))))
        hardware_parts += [_explicit(k, v) for k, v in self.extra_hw.items()]
        return _sequence(
            encode(univ.Integer(300)),
            encode(univ.Enumerated(self.attestation_level)),
            encode(univ.Integer(300)),
            encode(univ.Enumerated(self.keymint_level)),
            encode(univ.OctetString(self.challenge)),
            encode(univ.OctetString(b"")),
            software,
            _sequence(*hardware_parts),
        )


# ---- certificates -----------------------------------------------------------------------------
def new_key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def cert(
    subject: str,
    key: ec.EllipticCurvePrivateKey,
    issuer: str,
    issuer_key: ec.EllipticCurvePrivateKey,
    *,
    serial: int,
    attestation: bytes | None = None,
    provisioning: bytes | None = None,
    not_before: datetime = NOW - timedelta(days=30),
    not_after: datetime = NOW + timedelta(days=365),
) -> x509.Certificate:
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
        .public_key(key.public_key())
        .serial_number(serial)
        .not_valid_before(not_before)
        .not_valid_after(not_after)
    )
    if provisioning is not None:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(PROVISIONING_INFO_OID, provisioning), critical=False
        )
    if attestation is not None:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(ATTESTATION_OID, attestation), critical=False
        )
    return builder.sign(issuer_key, hashes.SHA256())


def der(certificate: x509.Certificate) -> bytes:
    return certificate.public_bytes(serialization.Encoding.DER)


@dataclass
class Chain:
    root_key: ec.EllipticCurvePrivateKey
    root: x509.Certificate
    inter_key: ec.EllipticCurvePrivateKey
    inter: x509.Certificate
    leaf_key: ec.EllipticCurvePrivateKey
    leaf: x509.Certificate

    def der(self) -> list[bytes]:
        return [der(self.leaf), der(self.inter), der(self.root)]

    def with_leaf(self, leaf: x509.Certificate) -> Chain:
        return replace(self, leaf=leaf)


def chain(
    device: Device | None = None,
    *,
    inter_after: datetime | None = None,
    root: tuple[ec.EllipticCurvePrivateKey, x509.Certificate] | None = None,
    leaf_key: ec.EllipticCurvePrivateKey | None = None,
) -> Chain:
    inter_key = new_key()
    leaf_key = leaf_key or new_key()
    if root is None:
        root_key = new_key()
        root_cert = cert("Test Root", root_key, "Test Root", root_key, serial=0x1001)
    else:
        root_key, root_cert = root
    inter = cert(
        "Test Attestation CA",
        inter_key,
        "Test Root",
        root_key,
        serial=0xA11CE,
        not_after=inter_after or NOW + timedelta(days=365),
    )
    leaf = cert(
        "Android Keystore Key",
        leaf_key,
        "Test Attestation CA",
        inter_key,
        serial=0x1EAF,
        attestation=(device or Device()).key_description(),
    )
    return Chain(root_key, root_cert, inter_key, inter, leaf_key, leaf)


def policy_for(chain_: Chain, **overrides: object) -> Policy:
    values: dict[str, object] = {
        "trusted_root_spkis": frozenset({spki_der(chain_.root)}),
        "package_name": PACKAGE,
        "signing_cert_sha256": frozenset({RELEASE_SHA256}),
        "min_os_patch_level": 202501,
    }
    values.update(overrides)
    return Policy(**values)  # type: ignore[arg-type]
