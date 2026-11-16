# ruff: noqa: N818, TRY301, PLR0912, PLR0915, RUF007, TRY004  # one linear verification policy
"""Android hardware-backed Key Attestation: the server-side verifier (owner decision D-139,
Q-064 option C; Android "Verifying hardware-backed key pairs with key attestation").

The app generates an EC P-256 key inside the Android Keystore with a server challenge and sends
the key's certificate chain (leaf first). This module decides whether that chain proves what
the policy needs. It never trusts the device: everything is checked here.

1. **The chain.** Every certificate is signed by the next one and the last one's public key is
   a pinned Google hardware attestation root (``GOOGLE_ROOTS``: the RSA root with subject
   ``SERIALNUMBER=f92009e853b6b045`` and the ECDSA P-384 "Key Attestation CA1" that began
   signing on 2026-02-01). Any other root proves nothing about secure hardware.
2. **Validity.** Every certificate is within its validity period, except that chains ending at
   the legacy RSA factory root may contain expired certificates (Google: "Expired factory keys:
   still trustworthy" unless revoked). RKP chains (the EC root) are always checked.
3. **Revocation.** No certificate serial (lowercase hex) is ``REVOKED`` or ``SUSPENDED`` in
   Google's status list (``https://android.googleapis.com/attestation/status``), which the
   caller passes in (``attestation_status`` keeps it fresh).
4. **The extension.** Only the attestation extension nearest the root is trusted; later copies
   could be added by an attacker extending the chain with a genuine key. When the provisioning
   information extension (RKP) is present, the attestation extension must sit in the very next
   certificate, as Google documents.
5. **The key description.** Attestation and KeyMint security level TEE or StrongBox (never
   Software); the challenge equals the server's single-use challenge; the root of trust shows a
   locked bootloader and ``Verified`` boot; ``attestationApplicationId`` names exactly the
   expected package with one of the expected signing-certificate digests; the OS patch level is
   at least the policy minimum.

Every refusal is an :class:`AttestationRejected` with a stable, non-sensitive reason code that
is logged server-side; the client only ever sees ``INTEGRITY_CHECK_FAILED``.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from typing import Final

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from pyasn1.codec.der.decoder import decode as der_decode
from pyasn1.type import namedtype, univ

ATTESTATION_OID: Final = x509.ObjectIdentifier("1.3.6.1.4.1.11129.2.1.17")
PROVISIONING_INFO_OID: Final = x509.ObjectIdentifier("1.3.6.1.4.1.11129.2.1.30")
LEGACY_FACTORY_ROOT_SERIAL: Final = "f92009e853b6b045"  # subject SERIALNUMBER of the RSA roots

MAX_CHAIN_LENGTH: Final = 10
MAX_CERTIFICATE_BYTES: Final = 8192

# Google's attestation roots (developer.android.com/privacy-and-security/security-key-attestation,
# "Root certificates", read 2026-11-16). The RSA root key is shared by every RSA root Google has
# issued since 2016 (only the self-signed certificate was re-issued), so pinning its public key
# covers all of them. The EC root ("Key Attestation CA1") signs RKP chains from 2026-02-01.
GOOGLE_ROOT_RSA_PEM: Final = """-----BEGIN CERTIFICATE-----
MIIFHDCCAwSgAwIBAgIJAPHBcqaZ6vUdMA0GCSqGSIb3DQEBCwUAMBsxGTAXBgNV
BAUTEGY5MjAwOWU4NTNiNmIwNDUwHhcNMjIwMzIwMTgwNzQ4WhcNNDIwMzE1MTgw
NzQ4WjAbMRkwFwYDVQQFExBmOTIwMDllODUzYjZiMDQ1MIICIjANBgkqhkiG9w0B
AQEFAAOCAg8AMIICCgKCAgEAr7bHgiuxpwHsK7Qui8xUFmOr75gvMsd/dTEDDJdS
Sxtf6An7xyqpRR90PL2abxM1dEqlXnf2tqw1Ne4Xwl5jlRfdnJLmN0pTy/4lj4/7
tv0Sk3iiKkypnEUtR6WfMgH0QZfKHM1+di+y9TFRtv6y//0rb+T+W8a9nsNL/ggj
nar86461qO0rOs2cXjp3kOG1FEJ5MVmFmBGtnrKpa73XpXyTqRxB/M0n1n/W9nGq
C4FSYa04T6N5RIZGBN2z2MT5IKGbFlbC8UrW0DxW7AYImQQcHtGl/m00QLVWutHQ
oVJYnFPlXTcHYvASLu+RhhsbDmxMgJJ0mcDpvsC4PjvB+TxywElgS70vE0XmLD+O
JtvsBslHZvPBKCOdT0MS+tgSOIfga+z1Z1g7+DVagf7quvmag8jfPioyKvxnK/Eg
sTUVi2ghzq8wm27ud/mIM7AY2qEORR8Go3TVB4HzWQgpZrt3i5MIlCaY504LzSRi
igHCzAPlHws+W0rB5N+er5/2pJKnfBSDiCiFAVtCLOZ7gLiMm0jhO2B6tUXHI/+M
RPjy02i59lINMRRev56GKtcd9qO/0kUJWdZTdA2XoS82ixPvZtXQpUpuL12ab+9E
aDK8Z4RHJYYfCT3Q5vNAXaiWQ+8PTWm2QgBR/bkwSWc+NpUFgNPN9PvQi8WEg5Um
AGMCAwEAAaNjMGEwHQYDVR0OBBYEFDZh4QB8iAUJUYtEbEf/GkzJ6k8SMB8GA1Ud
IwQYMBaAFDZh4QB8iAUJUYtEbEf/GkzJ6k8SMA8GA1UdEwEB/wQFMAMBAf8wDgYD
VR0PAQH/BAQDAgIEMA0GCSqGSIb3DQEBCwUAA4ICAQB8cMqTllHc8U+qCrOlg3H7
174lmaCsbo/bJ0C17JEgMLb4kvrqsXZs01U3mB/qABg/1t5Pd5AORHARs1hhqGIC
W/nKMav574f9rZN4PC2ZlufGXb7sIdJpGiO9ctRhiLuYuly10JccUZGEHpHSYM2G
tkgYbZba6lsCPYAAP83cyDV+1aOkTf1RCp/lM0PKvmxYN10RYsK631jrleGdcdkx
oSK//mSQbgcWnmAEZrzHoF1/0gso1HZgIn0YLzVhLSA/iXCX4QT2h3J5z3znluKG
1nv8NQdxei2DIIhASWfu804CA96cQKTTlaae2fweqXjdN1/v2nqOhngNyz1361mF
mr4XmaKH/ItTwOe72NI9ZcwS1lVaCvsIkTDCEXdm9rCNPAY10iTunIHFXRh+7KPz
lHGewCq/8TOohBRn0/NNfh7uRslOSZ/xKbN9tMBtw37Z8d2vvnXq/YWdsm1+JLVw
n6yYD/yacNJBlwpddla8eaVMjsF6nBnIgQOf9zKSe06nSTqvgwUHosgOECZJZ1Eu
zbH4yswbt02tKtKEFhx+v+OTge/06V+jGsqTWLsfrOCNLuA8H++z+pUENmpqnnHo
vaI47gC+TNpkgYGkkBT6B/m/U01BuOBBTzhIlMEZq9qkDWuM2cA5kW5V3FJUcfHn
w1IdYIg2Wxg7yHcQZemFQg==
-----END CERTIFICATE-----
"""

GOOGLE_ROOT_EC_CA1_PEM: Final = """-----BEGIN CERTIFICATE-----
MIICIjCCAaigAwIBAgIRAISp0Cl7DrWK5/8OgN52BgUwCgYIKoZIzj0EAwMwUjEc
MBoGA1UEAwwTS2V5IEF0dGVzdGF0aW9uIENBMTEQMA4GA1UECwwHQW5kcm9pZDET
MBEGA1UECgwKR29vZ2xlIExMQzELMAkGA1UEBhMCVVMwHhcNMjUwNzE3MjIzMjE4
WhcNMzUwNzE1MjIzMjE4WjBSMRwwGgYDVQQDDBNLZXkgQXR0ZXN0YXRpb24gQ0Ex
MRAwDgYDVQQLDAdBbmRyb2lkMRMwEQYDVQQKDApHb29nbGUgTExDMQswCQYDVQQG
EwJVUzB2MBAGByqGSM49AgEGBSuBBAAiA2IABCPaI3FO3z5bBQo8cuiEas4HjqCt
G/mLFfRT0MsIssPBEEU5Cfbt6sH5yOAxqEi5QagpU1yX4HwnGb7OtBYpDTB57uH5
Eczm34A5FNijV3s0/f0UPl7zbJcTx6xwqMIRq6NCMEAwDwYDVR0TAQH/BAUwAwEB
/zAOBgNVHQ8BAf8EBAMCAQYwHQYDVR0OBBYEFFIyuyz7RkOb3NaBqQ5lZuA0QepA
MAoGCCqGSM49BAMDA2gAMGUCMETfjPO/HwqReR2CS7p0ZWoD/LHs6hDi422opifH
EUaYLxwGlT9SLdjkVpz0UUOR5wIxAIoGyxGKRHVTpqpGRFiJtQEOOTp/+s1GcxeY
uR2zh/80lQyu9vAFCj6E4AXc+osmRg==
-----END CERTIFICATE-----
"""


class SecurityLevel(IntEnum):
    SOFTWARE = 0
    TRUSTED_ENVIRONMENT = 1
    STRONG_BOX = 2


class VerifiedBootState(IntEnum):
    VERIFIED = 0
    SELF_SIGNED = 1
    UNVERIFIED = 2
    FAILED = 3


HARDWARE_LEVELS: Final = frozenset({SecurityLevel.TRUSTED_ENVIRONMENT, SecurityLevel.STRONG_BOX})


class AttestationRejected(Exception):
    """The attestation must not be trusted. ``reason`` is a stable, non-sensitive code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---- ASN.1 (only the parts this policy reads; everything else is kept as opaque `Any`) -----
class RootOfTrust(univ.Sequence):  # type: ignore[misc]
    componentType = namedtype.NamedTypes(  # noqa: N815 - pyasn1 API
        namedtype.NamedType("verifiedBootKey", univ.OctetString()),
        namedtype.NamedType("deviceLocked", univ.Boolean()),
        namedtype.NamedType("verifiedBootState", univ.Enumerated()),
        namedtype.OptionalNamedType("verifiedBootHash", univ.OctetString()),
    )


class AttestationPackageInfo(univ.Sequence):  # type: ignore[misc]
    componentType = namedtype.NamedTypes(  # noqa: N815
        namedtype.NamedType("packageName", univ.OctetString()),
        namedtype.NamedType("version", univ.Integer()),
    )


class AttestationApplicationId(univ.Sequence):  # type: ignore[misc]
    componentType = namedtype.NamedTypes(  # noqa: N815
        namedtype.NamedType("packageInfos", univ.SetOf(componentType=AttestationPackageInfo())),
        namedtype.NamedType("signatureDigests", univ.SetOf(componentType=univ.OctetString())),
    )


# AuthorizationList tags read by this policy. Every other tag is skipped generically.
TAG_ROOT_OF_TRUST: Final = 704
TAG_OS_PATCH_LEVEL: Final = 706
TAG_ATTESTATION_APPLICATION_ID: Final = 709


class KeyDescription(univ.Sequence):  # type: ignore[misc]
    componentType = namedtype.NamedTypes(  # noqa: N815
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
    except Exception as exc:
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


def spki_der(cert: x509.Certificate) -> bytes:
    return cert.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def _is_legacy_factory_root(root: x509.Certificate) -> bool:
    serials = root.subject.get_attributes_for_oid(x509.NameOID.SERIAL_NUMBER)
    return any(attr.value == LEGACY_FACTORY_ROOT_SERIAL for attr in serials)


def _has_extension(cert: x509.Certificate, oid: x509.ObjectIdentifier) -> bool:
    try:
        cert.extensions.get_extension_for_oid(oid)
    except x509.ExtensionNotFound:
        return False
    return True


def google_roots() -> frozenset[bytes]:
    """The pinned Google roots' SubjectPublicKeyInfo (DER)."""
    return frozenset(
        spki_der(x509.load_pem_x509_certificate(pem.encode("ascii")))
        for pem in (GOOGLE_ROOT_RSA_PEM, GOOGLE_ROOT_EC_CA1_PEM)
    )


@dataclass(frozen=True, slots=True)
class Policy:
    trusted_root_spkis: frozenset[bytes]  # DER SubjectPublicKeyInfo of the pinned roots
    package_name: str
    signing_cert_sha256: frozenset[bytes]  # accepted signing-certificate SHA-256 digests
    min_os_patch_level: int  # YYYYMM, e.g. 202501


@dataclass(frozen=True, slots=True)
class VerifiedChain:
    attestation: Attestation
    leaf_spki: bytes  # DER SubjectPublicKeyInfo of the attested (device) key
    serials: tuple[str, ...]  # lowercase hex, leaf first (for later revocation sweeps)
    root_kind: str  # "RSA_FACTORY" or "EC_CA1"


def verify_attestation(
    chain_der: Iterable[bytes],
    *,
    expected_challenge: bytes,
    policy: Policy,
    revoked_serials: Mapping[str, str],
    now: datetime,
) -> VerifiedChain:
    """Verify a leaf-first certificate chain; return the trusted attestation or raise."""
    encoded = list(chain_der)
    if len(encoded) > MAX_CHAIN_LENGTH or any(len(der) > MAX_CERTIFICATE_BYTES for der in encoded):
        raise AttestationRejected("chain_too_large")
    try:
        chain = [x509.load_der_x509_certificate(der) for der in encoded]
    except ValueError as exc:
        raise AttestationRejected("malformed_certificate") from exc
    if len(chain) < 2:
        raise AttestationRejected("chain_too_short")
    root = chain[-1]
    if spki_der(root) not in policy.trusted_root_spkis:
        raise AttestationRejected("untrusted_root")
    for child, issuer in zip(chain, chain[1:], strict=False):
        _verify_signed_by(child, issuer)
    _verify_signed_by(root, root)  # the pinned root is self-signed
    legacy = _is_legacy_factory_root(root)
    serials: list[str] = []
    for cert in chain:
        serial = format(cert.serial_number, "x")
        serials.append(serial)
        if serial in revoked_serials:
            raise AttestationRejected("revoked_certificate")
        expired = not (cert.not_valid_before_utc <= now <= cert.not_valid_after_utc)
        if expired and not legacy:
            raise AttestationRejected("certificate_outside_validity")

    # Only the attestation extension nearest the root is trusted. With RKP the provisioning
    # information extension comes first and the attestation extension must follow immediately.
    extension: x509.Extension[x509.ExtensionType] | None = None
    from_root = list(reversed(chain))
    for position, cert in enumerate(from_root):
        if _has_extension(cert, PROVISIONING_INFO_OID):
            if position + 1 >= len(from_root) or not _has_extension(
                from_root[position + 1], ATTESTATION_OID
            ):
                raise AttestationRejected("attestation_extension_misplaced")
            extension = from_root[position + 1].extensions.get_extension_for_oid(ATTESTATION_OID)
            break
        if _has_extension(cert, ATTESTATION_OID):
            extension = cert.extensions.get_extension_for_oid(ATTESTATION_OID)
            break
    if extension is None:
        raise AttestationRejected("no_attestation_extension")
    raw = extension.value.value if isinstance(extension.value, x509.UnrecognizedExtension) else b""
    attestation = parse_key_description(raw)

    if attestation.attestation_security_level not in HARDWARE_LEVELS:
        raise AttestationRejected("software_attestation")
    if attestation.keymint_security_level not in HARDWARE_LEVELS:
        raise AttestationRejected("software_key")
    if not hmac.compare_digest(attestation.challenge, expected_challenge):
        raise AttestationRejected("challenge_mismatch")
    if not attestation.device_locked:
        raise AttestationRejected("bootloader_unlocked")
    if attestation.verified_boot_state != VerifiedBootState.VERIFIED:
        raise AttestationRejected("boot_not_verified")
    if attestation.package_names != frozenset({policy.package_name}):
        raise AttestationRejected("wrong_package")
    if len(attestation.signature_digests) != 1 or not (
        attestation.signature_digests <= policy.signing_cert_sha256
    ):
        raise AttestationRejected("wrong_signing_certificate")
    if attestation.os_patch_level is None or attestation.os_patch_level < policy.min_os_patch_level:
        raise AttestationRejected("os_patch_too_old")
    leaf_key = chain[0].public_key()
    if not isinstance(leaf_key, ec.EllipticCurvePublicKey) or not isinstance(
        leaf_key.curve, ec.SECP256R1
    ):
        raise AttestationRejected("unsupported_device_key")
    return VerifiedChain(
        attestation=attestation,
        leaf_spki=spki_der(chain[0]),
        serials=tuple(serials),
        root_kind="RSA_FACTORY" if legacy else "EC_CA1",
    )


_FINGERPRINT = re.compile(r"^([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}$")


def signing_cert_sha256_from_fingerprint(fingerprint: str) -> bytes:
    """'D3:E2:...' (keytool SHA-256) -> 32 raw bytes."""
    if not _FINGERPRINT.match(fingerprint):
        raise ValueError("not a SHA-256 fingerprint")
    return bytes.fromhex(fingerprint.replace(":", ""))


def parse_status_list(document: Mapping[str, object]) -> dict[str, str]:
    """Google's status list (``{"entries": {"<serial hex>": {"status": ...}}}``) to
    ``{serial: status}`` for ``REVOKED`` and ``SUSPENDED`` entries."""
    entries = document.get("entries")
    if not isinstance(entries, Mapping):
        raise ValueError("status list has no entries")
    revoked: dict[str, str] = {}
    for serial, entry in entries.items():
        if not isinstance(serial, str) or not isinstance(entry, Mapping):
            raise ValueError("malformed status entry")
        status = entry.get("status")
        if status in {"REVOKED", "SUSPENDED"}:
            revoked[serial.lower()] = str(status)
    return revoked
