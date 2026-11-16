# ruff: noqa: N815, N818, TRY301, PLR0912, RUF007  # PoC: pyasn1 requires componentType; one linear policy
# mypy: disable-error-code="import-untyped,misc"
"""PROOF OF CONCEPT ONLY (Q-064, 2026-11-15). Not imported by the application, not deployed,
and it does not change STRADING_INTEGRITY_MODE. It exists so the owner can review evidence for
an APK-only alternative to Play Integrity: Android hardware-backed Key Attestation.

What it verifies, server side (Android "Verifying hardware-backed key pairs with key attestation"):

1. The chain: every certificate is signed by the next one, and the last one's public key is a
   pinned Google hardware attestation root. Any other root is refused (a software-only or
   unknown root proves nothing about secure hardware).
2. Validity: every certificate is within its validity period, except that certificates which
   chain to the legacy RSA factory root (subject SERIALNUMBER=f92009e853b6b045) may be expired
   (Google: "Expired factory keys: still trustworthy" unless revoked).
3. Revocation: no certificate serial (lowercase hex) is REVOKED or SUSPENDED in Google's status
   list (https://android.googleapis.com/attestation/status), passed in by the caller.
4. The attestation extension (OID 1.3.6.1.4.1.11129.2.1.17): only its FIRST occurrence counting
   from the root is trusted (later copies could be added by an attacker extending the chain).
5. The KeyDescription: attestation and KeyMint security level TEE or StrongBox (never Software);
   the challenge equals the server's fresh, single-use challenge; rootOfTrust shows a locked
   bootloader and verifiedBootState Verified; attestationApplicationId names exactly the
   expected package and the expected signing-certificate SHA-256; the OS patch level is recent
   enough.

What it does NOT establish (unlike Play Integrity): Google Play licensing, Play Protect verdicts,
"app recognised by Google Play", or any device-reputation signal. Challenge storage, one-time
use and the follow-up proof-of-possession are the caller's job (see the Q-064 report).

The maintained reference verifier is Google's Kotlin library (github.com/android/keyattestation);
a production version should use it (a JVM side service) or match its tests.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from pyasn1.codec.der.decoder import decode as der_decode
from pyasn1.type import namedtype, tag, univ

ATTESTATION_OID = x509.ObjectIdentifier("1.3.6.1.4.1.11129.2.1.17")
LEGACY_FACTORY_ROOT_SERIAL = "f92009e853b6b045"  # subject SERIALNUMBER of the RSA roots


class SecurityLevel(IntEnum):
    SOFTWARE = 0
    TRUSTED_ENVIRONMENT = 1
    STRONG_BOX = 2


class VerifiedBootState(IntEnum):
    VERIFIED = 0
    SELF_SIGNED = 1
    UNVERIFIED = 2
    FAILED = 3


class AttestationRejected(Exception):
    """The attestation must not be trusted. ``reason`` is a stable, non-sensitive code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---- ASN.1 (only the parts this policy reads; everything else is kept as opaque `Any`) -----
def _explicit(number: int, component: univ.Asn1Item) -> univ.Asn1Item:
    return component.subtype(explicitTag=tag.Tag(tag.tagClassContext, tag.tagFormatSimple, number))


class RootOfTrust(univ.Sequence):
    componentType = namedtype.NamedTypes(
        namedtype.NamedType("verifiedBootKey", univ.OctetString()),
        namedtype.NamedType("deviceLocked", univ.Boolean()),
        namedtype.NamedType("verifiedBootState", univ.Enumerated()),
        namedtype.OptionalNamedType("verifiedBootHash", univ.OctetString()),
    )


class AttestationPackageInfo(univ.Sequence):
    componentType = namedtype.NamedTypes(
        namedtype.NamedType("packageName", univ.OctetString()),
        namedtype.NamedType("version", univ.Integer()),
    )


class AttestationApplicationId(univ.Sequence):
    componentType = namedtype.NamedTypes(
        namedtype.NamedType("packageInfos", univ.SetOf(componentType=AttestationPackageInfo())),
        namedtype.NamedType("signatureDigests", univ.SetOf(componentType=univ.OctetString())),
    )


# AuthorizationList tags read by this policy. Every other tag is skipped generically.
TAG_ROOT_OF_TRUST = 704
TAG_OS_PATCH_LEVEL = 706
TAG_ATTESTATION_APPLICATION_ID = 709


class KeyDescription(univ.Sequence):
    componentType = namedtype.NamedTypes(
        namedtype.NamedType("attestationVersion", univ.Integer()),
        namedtype.NamedType("attestationSecurityLevel", univ.Enumerated()),
        namedtype.NamedType("keyMintVersion", univ.Integer()),
        namedtype.NamedType("keyMintSecurityLevel", univ.Enumerated()),
        namedtype.NamedType("attestationChallenge", univ.OctetString()),
        namedtype.NamedType("uniqueId", univ.OctetString()),
        namedtype.NamedType("softwareEnforced", univ.Any()),
        namedtype.NamedType("hardwareEnforced", univ.Any()),
    )


def _authorization_list(der: bytes) -> dict[int, bytes]:
    """Split an AuthorizationList SEQUENCE into {context tag number: inner DER}."""
    seq, rest = der_decode(der, asn1Spec=univ.SequenceOf(componentType=univ.Any()))
    if rest:
        raise AttestationRejected("malformed_authorization_list")
    found: dict[int, bytes] = {}
    for item in seq:
        raw = bytes(item)
        tag_number, header = _context_tag(raw)
        found[tag_number] = raw[header:]
    return found


def _context_tag(raw: bytes) -> tuple[int, int]:
    """(tag number, header length) of an EXPLICIT context-specific, constructed TLV."""
    if not raw or raw[0] & 0xE0 != 0xA0:
        raise AttestationRejected("malformed_authorization_list")
    index = 1
    number = raw[0] & 0x1F
    if number == 0x1F:  # high-tag-number form
        number = 0
        while True:
            byte = raw[index]
            index += 1
            number = (number << 7) | (byte & 0x7F)
            if not byte & 0x80:
                break
    length = raw[index]
    index += 1
    if length & 0x80:
        index += length & 0x7F
    return number, index


@dataclass(frozen=True, slots=True)
class Attestation:
    attestation_version: int
    attestation_security_level: SecurityLevel
    keymint_security_level: SecurityLevel
    challenge: bytes
    device_locked: bool
    verified_boot_state: VerifiedBootState
    package_names: frozenset[str]
    signature_digests: frozenset[bytes]
    os_patch_level: int | None


def parse_key_description(der: bytes) -> Attestation:
    try:
        description, rest = der_decode(der, asn1Spec=KeyDescription())
        if rest:
            raise AttestationRejected("malformed_key_description")
        software = _authorization_list(bytes(description["softwareEnforced"]))
        hardware = _authorization_list(bytes(description["hardwareEnforced"]))
        if TAG_ROOT_OF_TRUST not in hardware:  # must come from the secure hardware
            raise AttestationRejected("no_hardware_root_of_trust")
        root, _ = der_decode(hardware[TAG_ROOT_OF_TRUST], asn1Spec=RootOfTrust())
        app_raw = software.get(TAG_ATTESTATION_APPLICATION_ID) or hardware.get(
            TAG_ATTESTATION_APPLICATION_ID
        )
        if app_raw is None:
            raise AttestationRejected("no_application_id")
        app_octets, _ = der_decode(app_raw, asn1Spec=univ.OctetString())
        app, _ = der_decode(bytes(app_octets), asn1Spec=AttestationApplicationId())
        patch = hardware.get(TAG_OS_PATCH_LEVEL)
        os_patch = int(der_decode(patch, asn1Spec=univ.Integer())[0]) if patch else None
        return Attestation(
            attestation_version=int(description["attestationVersion"]),
            attestation_security_level=SecurityLevel(int(description["attestationSecurityLevel"])),
            keymint_security_level=SecurityLevel(int(description["keyMintSecurityLevel"])),
            challenge=bytes(description["attestationChallenge"]),
            device_locked=bool(root["deviceLocked"]),
            verified_boot_state=VerifiedBootState(int(root["verifiedBootState"])),
            package_names=frozenset(
                bytes(info["packageName"]).decode("utf-8") for info in app["packageInfos"]
            ),
            signature_digests=frozenset(bytes(d) for d in app["signatureDigests"]),
            os_patch_level=os_patch,
        )
    except AttestationRejected:
        raise
    except Exception as exc:  # any parsing failure means "not trusted"
        raise AttestationRejected("malformed_key_description") from exc


# ---- the chain ----------------------------------------------------------------------------
def _verify_signed_by(child: x509.Certificate, issuer: x509.Certificate) -> None:
    key = issuer.public_key()
    algorithm = child.signature_hash_algorithm
    if algorithm is None:
        raise AttestationRejected("unsupported_signature")
    try:
        if isinstance(key, rsa.RSAPublicKey):
            key.verify(child.signature, child.tbs_certificate_bytes, padding.PKCS1v15(), algorithm)
        elif isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(child.signature, child.tbs_certificate_bytes, ec.ECDSA(algorithm))
        else:
            raise AttestationRejected("unsupported_signature")
    except InvalidSignature as exc:
        raise AttestationRejected("bad_chain_signature") from exc


def _spki(cert: x509.Certificate) -> bytes:
    return cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _is_legacy_factory_root(root: x509.Certificate) -> bool:
    serials = root.subject.get_attributes_for_oid(x509.NameOID.SERIAL_NUMBER)
    return any(attr.value == LEGACY_FACTORY_ROOT_SERIAL for attr in serials)


@dataclass(frozen=True, slots=True)
class Policy:
    trusted_root_spkis: frozenset[bytes]  # DER SubjectPublicKeyInfo of the pinned Google roots
    package_name: str
    signing_cert_sha256: bytes  # the release key's certificate SHA-256 (32 bytes)
    min_os_patch_level: int  # YYYYMM, e.g. 202501
    allow_strongbox_or_tee: frozenset[SecurityLevel] = frozenset(
        {SecurityLevel.TRUSTED_ENVIRONMENT, SecurityLevel.STRONG_BOX}
    )


def verify_attestation(
    chain_der: Iterable[bytes],
    *,
    expected_challenge: bytes,
    policy: Policy,
    revoked_serials: Mapping[str, str],
    now: datetime,
) -> Attestation:
    """Verify a leaf-first certificate chain; return the trusted attestation or raise."""
    chain = [x509.load_der_x509_certificate(der) for der in chain_der]
    if len(chain) < 2:
        raise AttestationRejected("chain_too_short")
    root = chain[-1]
    if _spki(root) not in policy.trusted_root_spkis:
        raise AttestationRejected("untrusted_root")
    for child, issuer in zip(chain, chain[1:], strict=False):
        _verify_signed_by(child, issuer)
    _verify_signed_by(root, root)  # the pinned root is self-signed
    legacy = _is_legacy_factory_root(root)
    for cert in chain:
        serial = format(cert.serial_number, "x")
        if serial in revoked_serials:
            raise AttestationRejected("revoked_certificate")
        expired = not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc)
        if expired and not legacy:
            raise AttestationRejected("certificate_outside_validity")

    # Only the first attestation extension counting from the root is trusted.
    extension = None
    for cert in reversed(chain):
        try:
            extension = cert.extensions.get_extension_for_oid(ATTESTATION_OID)
        except x509.ExtensionNotFound:
            continue
        break
    if extension is None:
        raise AttestationRejected("no_attestation_extension")
    raw = extension.value.value if isinstance(extension.value, x509.UnrecognizedExtension) else b""
    attestation = parse_key_description(raw)

    if attestation.attestation_security_level not in policy.allow_strongbox_or_tee:
        raise AttestationRejected("software_attestation")
    if attestation.keymint_security_level not in policy.allow_strongbox_or_tee:
        raise AttestationRejected("software_key")
    if not hmac.compare_digest(attestation.challenge, expected_challenge):
        raise AttestationRejected("challenge_mismatch")
    if not attestation.device_locked:
        raise AttestationRejected("bootloader_unlocked")
    if attestation.verified_boot_state != VerifiedBootState.VERIFIED:
        raise AttestationRejected("boot_not_verified")
    if attestation.package_names != frozenset({policy.package_name}):
        raise AttestationRejected("wrong_package")
    if attestation.signature_digests != frozenset({policy.signing_cert_sha256}):
        raise AttestationRejected("wrong_signing_certificate")
    if attestation.os_patch_level is None or attestation.os_patch_level < policy.min_os_patch_level:
        raise AttestationRejected("os_patch_too_old")
    return attestation


def signing_cert_sha256_from_fingerprint(fingerprint: str) -> bytes:
    """'D3:E2:...' (keytool SHA-256) -> 32 raw bytes."""
    raw = bytes.fromhex(fingerprint.replace(":", ""))
    if len(raw) != hashlib.sha256().digest_size:
        raise ValueError("not a SHA-256 fingerprint")
    return raw
