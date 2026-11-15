# ruff: noqa: S101  # PoC tests live outside tests/ so pytest asserts are flagged
# mypy: disable-error-code="import-untyped,var-annotated"
"""Q-064 proof of concept: the Key Attestation verifier refuses every way an attestation can be
untrustworthy. Synthetic chains under a TEST root stand in for a device (a real phone's chain
needs the owner's supervised phone test); the policy logic is the same.

Run: python -m pytest -q poc/key_attestation (inside the backend test image).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pyasn1.codec.der.encoder import encode
from pyasn1.type import univ

from poc.key_attestation.verifier import (
    ATTESTATION_OID,
    AttestationRejected,
    Policy,
    SecurityLevel,
    signing_cert_sha256_from_fingerprint,
    verify_attestation,
)

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=UTC)
PACKAGE = "com.strading.app"
# The owner's customer release certificate SHA-256 (public fingerprint, D-089 keystore).
RELEASE_SHA256 = signing_cert_sha256_from_fingerprint(
    "D3:E2:B5:8E:35:3C:44:0C:FD:01:F2:4E:56:9B:E8:EE:05:54:75:68:CE:4C:E3:74:00:B8:96:18:26:E0:5C:AA"
)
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
        digits = []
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
def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _cert(
    subject: str,
    key: ec.EllipticCurvePrivateKey,
    issuer: str,
    issuer_key: ec.EllipticCurvePrivateKey,
    *,
    serial: int,
    attestation: bytes | None = None,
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
    if attestation is not None:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(ATTESTATION_OID, attestation), critical=False
        )
    return builder.sign(issuer_key, hashes.SHA256())


def _der(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


@dataclass
class Chain:
    root_key: ec.EllipticCurvePrivateKey
    root: x509.Certificate
    inter_key: ec.EllipticCurvePrivateKey
    inter: x509.Certificate
    leaf_key: ec.EllipticCurvePrivateKey
    leaf: x509.Certificate

    def der(self) -> list[bytes]:
        return [_der(self.leaf), _der(self.inter), _der(self.root)]


def _chain(device: Device | None = None, *, inter_after: datetime | None = None) -> Chain:
    root_key, inter_key, leaf_key = _key(), _key(), _key()
    root = _cert("Test Root", root_key, "Test Root", root_key, serial=0x1001)
    inter = _cert(
        "Test Attestation CA",
        inter_key,
        "Test Root",
        root_key,
        serial=0xA11CE,
        not_after=inter_after or NOW + timedelta(days=365),
    )
    leaf = _cert(
        "Android Keystore Key",
        leaf_key,
        "Test Attestation CA",
        inter_key,
        serial=0x1EAF,
        attestation=(device or Device()).key_description(),
    )
    return Chain(root_key, root, inter_key, inter, leaf_key, leaf)


def _policy(chain: Chain) -> Policy:
    spki = chain.root.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return Policy(
        trusted_root_spkis=frozenset({spki}),
        package_name=PACKAGE,
        signing_cert_sha256=RELEASE_SHA256,
        min_os_patch_level=202501,
    )


def _verify(
    chain: Chain,
    *,
    challenge: bytes = CHALLENGE,
    revoked: dict[str, str] | None = None,
    policy: Policy | None = None,
) -> object:
    return verify_attestation(
        chain.der(),
        expected_challenge=challenge,
        policy=policy or _policy(chain),
        revoked_serials=revoked or {},
        now=NOW,
    )


def _refused(reason: str, chain: Chain, **kwargs: object) -> None:
    with pytest.raises(AttestationRejected) as refused:
        _verify(chain, **kwargs)  # type: ignore[arg-type]
    assert refused.value.reason == reason


# ---- the cases --------------------------------------------------------------------------------
def test_a_genuine_hardware_attestation_is_trusted() -> None:
    result = _verify(_chain())
    assert result.package_names == frozenset({PACKAGE})  # type: ignore[attr-defined]
    assert result.attestation_security_level == SecurityLevel.TRUSTED_ENVIRONMENT  # type: ignore[attr-defined]


def test_strongbox_is_trusted_too() -> None:
    _verify(_chain(Device(attestation_level=2, keymint_level=2)))


def test_an_unknown_root_proves_nothing() -> None:
    chain = _chain()
    other = _chain()
    _refused("untrusted_root", chain, policy=_policy(other))


def test_a_chain_with_a_bad_signature_is_refused() -> None:
    chain = _chain()
    forged_leaf = _cert(
        "Android Keystore Key",
        chain.leaf_key,
        "Test Attestation CA",
        _key(),
        serial=0x1EAF,
        attestation=Device().key_description(),
    )
    _refused("bad_chain_signature", replace(chain, leaf=forged_leaf))


def test_software_attestation_or_a_software_key_is_refused() -> None:
    _refused("software_attestation", _chain(Device(attestation_level=0)))
    _refused("software_key", _chain(Device(keymint_level=0)))


def test_the_challenge_must_be_the_servers_fresh_one() -> None:
    _refused("challenge_mismatch", _chain(), challenge=hashlib.sha256(b"old").digest())


def test_an_unlocked_or_unverified_device_is_refused() -> None:
    _refused("bootloader_unlocked", _chain(Device(locked=False)))
    _refused("boot_not_verified", _chain(Device(boot_state=2)))
    _refused("boot_not_verified", _chain(Device(boot_state=1)))  # self-signed custom OS


def test_only_the_strading_package_with_the_release_key_is_accepted() -> None:
    _refused("wrong_package", _chain(Device(packages=("com.attacker.clone",))))
    _refused("wrong_package", _chain(Device(packages=(PACKAGE, "com.other.shared_uid"))))
    _refused("wrong_signing_certificate", _chain(Device(digests=(b"\x00" * 32,))))  # re-signed


def test_an_old_or_missing_os_patch_level_is_refused() -> None:
    _refused("os_patch_too_old", _chain(Device(os_patch=202212)))
    _refused("os_patch_too_old", _chain(Device(os_patch=None)))


def test_revoked_or_expired_certificates_are_refused() -> None:
    _refused("revoked_certificate", _chain(), revoked={"a11ce": "REVOKED"})
    _refused("revoked_certificate", _chain(), revoked={"a11ce": "SUSPENDED"})
    _refused("certificate_outside_validity", _chain(inter_after=NOW - timedelta(days=1)))


def test_an_extension_added_below_the_genuine_one_is_ignored() -> None:
    """An attacker holding a genuine attested key may sign a further certificate carrying a
    forged extension. Only the first extension counting from the root is trusted."""
    chain = _chain()
    fake_key = _key()
    forged = _cert(
        "forged",
        fake_key,
        "Android Keystore Key",
        chain.leaf_key,
        serial=0xBAD,
        attestation=Device(challenge=b"attacker-chosen-challenge-123456").key_description(),
    )
    extended = [_der(forged), *chain.der()]
    policy = _policy(chain)
    verify_attestation(
        extended, expected_challenge=CHALLENGE, policy=policy, revoked_serials={}, now=NOW
    )
    with pytest.raises(AttestationRejected) as refused:
        verify_attestation(
            extended,
            expected_challenge=b"attacker-chosen-challenge-123456",
            policy=policy,
            revoked_serials={},
            now=NOW,
        )
    assert refused.value.reason == "challenge_mismatch"


def test_garbage_extensions_and_short_chains_are_refused() -> None:
    chain = _chain()
    junk_leaf = _cert(
        "Android Keystore Key",
        chain.leaf_key,
        "Test Attestation CA",
        chain.inter_key,
        serial=0x1EAF,
        attestation=b"\x30\x03\x02\x01\x01",
    )
    _refused("malformed_key_description", replace(chain, leaf=junk_leaf))
    with pytest.raises(AttestationRejected):
        verify_attestation(
            [_der(chain.root)],
            expected_challenge=CHALLENGE,
            policy=_policy(chain),
            revoked_serials={},
            now=NOW,
        )
