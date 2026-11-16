"""The Key Attestation verifier refuses every way an attestation can be untrustworthy (D-139).

Synthetic chains under a TEST root stand in for a device (``tests/attestation_fixtures``); the
policy logic is identical for a real chain. Google's two pinned roots are checked for what can
be checked offline: they parse, they are self-signed, and the RSA one carries the legacy
factory subject the expiry exception keys on.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from strading.auth.key_attestation import (
    GOOGLE_ROOT_EC_CA1_PEM,
    GOOGLE_ROOT_RSA_PEM,
    LEGACY_FACTORY_ROOT_SERIAL,
    AttestationRejected,
    SecurityLevel,
    google_roots,
    parse_status_list,
    signing_cert_sha256_from_fingerprint,
    spki_der,
    verify_attestation,
)
from tests.attestation_fixtures import (
    CHALLENGE,
    NOW,
    PACKAGE,
    RELEASE_SHA256,
    Chain,
    Device,
    cert,
    chain,
    der,
    new_key,
    policy_for,
)


def _verify(
    chain_: Chain,
    *,
    challenge: bytes = CHALLENGE,
    revoked: dict[str, str] | None = None,
    policy: object = None,
) -> object:
    return verify_attestation(
        chain_.der(),
        expected_challenge=challenge,
        policy=policy or policy_for(chain_),  # type: ignore[arg-type]
        revoked_serials=revoked or {},
        now=NOW,
    )


def _refused(reason: str, chain_: Chain, **kwargs: object) -> None:
    with pytest.raises(AttestationRejected) as refused:
        _verify(chain_, **kwargs)  # type: ignore[arg-type]
    assert refused.value.reason == reason


# ---- accepted -----------------------------------------------------------------------------
def test_a_genuine_hardware_attestation_is_trusted() -> None:
    c = chain()
    result = verify_attestation(
        c.der(), expected_challenge=CHALLENGE, policy=policy_for(c), revoked_serials={}, now=NOW
    )
    assert result.attestation.package_names == frozenset({PACKAGE})
    assert result.attestation.attestation_security_level == SecurityLevel.TRUSTED_ENVIRONMENT
    assert result.leaf_spki == spki_der(c.leaf)
    assert result.serials == ("1eaf", "a11ce", "1001")
    assert result.root_kind == "EC_CA1"  # any non-legacy root is treated as an RKP-style root


def test_strongbox_is_trusted_too() -> None:
    _verify(chain(Device(attestation_level=2, keymint_level=2)))


def test_a_second_release_certificate_in_the_policy_is_accepted() -> None:
    debug = hashlib.sha256(b"debug certificate").digest()
    c = chain(Device(digests=(debug,)))
    _verify(c, policy=policy_for(c, signing_cert_sha256=frozenset({RELEASE_SHA256, debug})))


# ---- refused ------------------------------------------------------------------------------
def test_an_unknown_root_proves_nothing() -> None:
    _refused("untrusted_root", chain(), policy=policy_for(chain()))


def test_a_chain_with_a_bad_signature_is_refused() -> None:
    c = chain()
    forged_leaf = cert(
        "Android Keystore Key",
        c.leaf_key,
        "Test Attestation CA",
        new_key(),
        serial=0x1EAF,
        attestation=Device().key_description(),
    )
    _refused("bad_chain_signature", c.with_leaf(forged_leaf))


def test_software_attestation_or_a_software_key_is_refused() -> None:
    _refused("software_attestation", chain(Device(attestation_level=0)))
    _refused("software_key", chain(Device(keymint_level=0)))


def test_the_challenge_must_be_the_servers_fresh_one() -> None:
    _refused("challenge_mismatch", chain(), challenge=hashlib.sha256(b"old").digest())


def test_an_unlocked_or_unverified_device_is_refused() -> None:
    _refused("bootloader_unlocked", chain(Device(locked=False)))
    _refused("boot_not_verified", chain(Device(boot_state=2)))
    _refused("boot_not_verified", chain(Device(boot_state=1)))  # self-signed custom OS


def test_only_the_strading_package_with_the_release_key_is_accepted() -> None:
    _refused("wrong_package", chain(Device(packages=("com.attacker.clone",))))
    _refused("wrong_package", chain(Device(packages=(PACKAGE, "com.other.shared_uid"))))
    _refused("wrong_signing_certificate", chain(Device(digests=(b"\x00" * 32,))))  # re-signed
    _refused("wrong_signing_certificate", chain(Device(digests=(RELEASE_SHA256, b"\x01" * 32))))


def test_an_old_or_missing_os_patch_level_is_refused() -> None:
    _refused("os_patch_too_old", chain(Device(os_patch=202212)))
    _refused("os_patch_too_old", chain(Device(os_patch=None)))


def test_revoked_or_expired_certificates_are_refused() -> None:
    _refused("revoked_certificate", chain(), revoked={"a11ce": "REVOKED"})
    _refused("revoked_certificate", chain(), revoked={"a11ce": "SUSPENDED"})
    _refused("certificate_outside_validity", chain(inter_after=NOW - timedelta(days=1)))


def test_expired_certificates_are_tolerated_only_under_the_legacy_factory_root() -> None:
    """Google: keys of devices launched before 2021 chain to the RSA root with subject
    SERIALNUMBER=f92009e853b6b045 and may be expired; RKP chains never are."""
    root_key = new_key()
    name = x509.Name([x509.NameAttribute(x509.NameOID.SERIAL_NUMBER, LEGACY_FACTORY_ROOT_SERIAL)])
    legacy_root = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(root_key.public_key())
        .serial_number(0x1001)
        .not_valid_before(NOW - timedelta(days=3000))
        .not_valid_after(NOW - timedelta(days=1))  # the root itself is expired
        .sign(root_key, hashes.SHA256())
    )
    c = chain(root=(root_key, legacy_root), inter_after=NOW - timedelta(days=2))
    result = verify_attestation(
        c.der(), expected_challenge=CHALLENGE, policy=policy_for(c), revoked_serials={}, now=NOW
    )
    assert result.root_kind == "RSA_FACTORY"
    _refused("revoked_certificate", c, revoked={"1eaf": "REVOKED"})


def test_an_extension_added_below_the_genuine_one_is_ignored() -> None:
    """An attacker holding a genuine attested key may sign a further certificate carrying a
    forged extension. Only the extension nearest the root is trusted."""
    c = chain()
    forged = cert(
        "forged",
        new_key(),
        "Android Keystore Key",
        c.leaf_key,
        serial=0xBAD,
        attestation=Device(challenge=b"attacker-chosen-challenge-123456").key_description(),
    )
    extended = [der(forged), *c.der()]
    policy = policy_for(c)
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


def test_with_rkp_the_attestation_extension_must_follow_the_provisioning_one() -> None:
    """Google: when the provisioning information extension is present, the attestation
    extension must be in the immediately following certificate."""
    root_key = new_key()
    root = cert("Test Root", root_key, "Test Root", root_key, serial=0x1001)
    inter_key, leaf_key, extra_key = new_key(), new_key(), new_key()
    inter = cert(
        "RKP CA", inter_key, "Test Root", root_key, serial=0xA11CE, provisioning=b"\xa0\x00"
    )
    good_leaf = cert(
        "Key", leaf_key, "RKP CA", inter_key, serial=0x1EAF, attestation=Device().key_description()
    )
    good = Chain(root_key, root, inter_key, inter, leaf_key, good_leaf)
    verify_attestation(
        good.der(),
        expected_challenge=CHALLENGE,
        policy=policy_for(good),
        revoked_serials={},
        now=NOW,
    )
    # A certificate without the extension slipped in between: refused, not searched past.
    gap = cert("gap", extra_key, "RKP CA", inter_key, serial=0x9A9)
    leaf_below_gap = cert(
        "Key", leaf_key, "gap", extra_key, serial=0x1EAF, attestation=Device().key_description()
    )
    with pytest.raises(AttestationRejected) as refused:
        verify_attestation(
            [der(leaf_below_gap), der(gap), der(inter), der(root)],
            expected_challenge=CHALLENGE,
            policy=policy_for(good),
            revoked_serials={},
            now=NOW,
        )
    assert refused.value.reason == "attestation_extension_misplaced"


def test_garbage_extensions_short_and_oversized_chains_are_refused() -> None:
    c = chain()
    junk_leaf = cert(
        "Android Keystore Key",
        c.leaf_key,
        "Test Attestation CA",
        c.inter_key,
        serial=0x1EAF,
        attestation=b"\x30\x03\x02\x01\x01",
    )
    _refused("malformed_key_description", c.with_leaf(junk_leaf))
    for bad in ([der(c.root)], [b"\x30\x00", der(c.root)], [der(c.leaf)] * 11 + [der(c.root)]):
        with pytest.raises(AttestationRejected):
            verify_attestation(
                bad, expected_challenge=CHALLENGE, policy=policy_for(c), revoked_serials={}, now=NOW
            )


def test_a_non_p256_device_key_is_refused() -> None:
    c = chain(leaf_key=ec.generate_private_key(ec.SECP384R1()))
    _refused("unsupported_device_key", c)


# ---- Google's roots and the status list ---------------------------------------------------
def test_googles_pinned_roots_parse_and_are_self_signed() -> None:
    rsa_root = x509.load_pem_x509_certificate(GOOGLE_ROOT_RSA_PEM.encode())
    ec_root = x509.load_pem_x509_certificate(GOOGLE_ROOT_EC_CA1_PEM.encode())
    serials = rsa_root.subject.get_attributes_for_oid(x509.NameOID.SERIAL_NUMBER)
    assert [attr.value for attr in serials] == [LEGACY_FACTORY_ROOT_SERIAL]
    assert ec_root.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value == (
        "Key Attestation CA1"
    )
    assert isinstance(ec_root.public_key(), ec.EllipticCurvePublicKey)
    assert len(google_roots()) == 2
    for root in (rsa_root, ec_root):
        root.verify_directly_issued_by(root)


def test_the_status_list_keeps_only_revoked_and_suspended_entries() -> None:
    revoked = parse_status_list(
        {
            "entries": {
                "2C8CDDDFD5E03BFC": {"status": "REVOKED", "reason": "KEY_COMPROMISE"},
                "c8966fcb2fbb0d7a": {"status": "SUSPENDED"},
                "ffff": {"status": "SOMETHING_NEW"},
            }
        }
    )
    assert revoked == {"2c8cdddfd5e03bfc": "REVOKED", "c8966fcb2fbb0d7a": "SUSPENDED"}
    with pytest.raises(ValueError, match="entries"):
        parse_status_list({})
    with pytest.raises(ValueError, match="malformed"):
        parse_status_list({"entries": {"ab": "REVOKED"}})


def test_fingerprints_must_be_sha256() -> None:
    assert len(signing_cert_sha256_from_fingerprint("AA:" * 31 + "AA")) == 32
    with pytest.raises(ValueError, match="SHA-256"):
        signing_cert_sha256_from_fingerprint("AA:BB")
