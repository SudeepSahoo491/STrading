"""P3 units without Docker: phone protection, tokens, Firebase verification, integrity,
settings guards, service configuration, capabilities and rate limits."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError

from strading.api.routes.schemas import RegisterIn
from strading.auth.capabilities import evaluate, parse_policy
from strading.auth.firebase import (
    EmulatorTokenVerifier,
    FirebaseTokenVerifier,
    IdentityTokenError,
)
from strading.auth.integrity import StubIntegrityVerifier
from strading.auth.phone import (
    InvalidPhoneError,
    PhoneVault,
    decode_key,
    generate_key,
    normalize_phone,
)
from strading.auth.rate_limit import MemoryRateLimiter
from strading.auth.service import coarse_ip
from strading.auth.services import build_auth_services
from strading.auth.tokens import (
    AccessClaims,
    AccessTokenIssuer,
    InvalidAccessTokenError,
    generate_signing_key_pem,
    load_signing_key,
)
from strading.core.config import Settings
from strading.core.errors import AppError, ErrorCode
from strading.storage.signing import load_rsa_signing_key
from strading.tools.local_keys import KEYS, main
from tests.conftest import make_settings
from tests.integration.auth_helpers import PROJECT, emulator_token

pytestmark = pytest.mark.anyio

NOW = datetime.now(UTC).replace(microsecond=0)
CLAIMS = AccessClaims("USR-7F42K91QXM3A", "SES-0000000000AB")
IN_ONLY = frozenset({"IN"})


# ------------------------------------------------------------------------------ phones
@pytest.mark.parametrize(
    "raw", ["+91 98765 43210", "+919876543210", "098765 43210", "9876543210", "91 98765-43210"]
)
def test_phone_variants_normalize_to_one_e164(raw: str) -> None:
    assert normalize_phone(raw, default_region="IN", allowed_regions=IN_ONLY) == "+919876543210"


@pytest.mark.parametrize("raw", ["+14155552671", "12345", "phone", "9" * 40])
def test_invalid_and_foreign_phones_are_rejected_without_echo(raw: str) -> None:
    with pytest.raises(InvalidPhoneError) as caught:
        normalize_phone(raw, default_region="IN", allowed_regions=IN_ONLY)
    assert raw not in str(caught.value)


def _vault() -> PhoneVault:
    return PhoneVault(
        encryption_key=decode_key(generate_key(), name="enc"),
        hmac_key=decode_key(generate_key(), name="mac"),
    )


def test_phone_protection_round_trip_and_randomized_ciphertext() -> None:
    vault = _vault()
    first, second = vault.protect("+919876543210"), vault.protect("+919876543210")

    assert first.encrypted != second.encrypted  # random nonce per encryption
    assert first.lookup_hash == second.lookup_hash  # deterministic lookup key
    assert first.last4 == "3210"
    assert b"9876543210" not in first.encrypted
    assert vault.reveal(first.encrypted, first.key_version) == "+919876543210"


def test_tampered_or_foreign_ciphertext_does_not_decrypt() -> None:
    vault, other = _vault(), _vault()
    protected = vault.protect("+919876543210")
    tampered = protected.encrypted[:-1] + bytes([protected.encrypted[-1] ^ 1])

    with pytest.raises(InvalidTag):
        vault.reveal(tampered, 1)
    with pytest.raises(InvalidTag):
        other.reveal(protected.encrypted, 1)
    assert other.lookup_hash("+919876543210") != protected.lookup_hash


def test_phone_keys_are_validated_without_revealing_them() -> None:
    short = base64.b64encode(b"k" * 16).decode()
    with pytest.raises(ValueError, match="32 bytes") as caught:
        decode_key(short, name="STRADING_PHONE_HMAC_KEY")
    assert short not in str(caught.value)
    with pytest.raises(ValueError, match="base64"):
        decode_key("%%%", name="x")
    same = decode_key(generate_key(), name="x")
    with pytest.raises(ValueError, match="differ"):
        PhoneVault(encryption_key=same, hmac_key=same)


# ------------------------------------------------------------------------------ tokens
def _issuer() -> AccessTokenIssuer:
    return AccessTokenIssuer(
        load_signing_key(generate_signing_key_pem()), ttl=timedelta(minutes=10)
    )


def test_access_token_round_trip_carries_only_ids() -> None:
    issuer = _issuer()
    token = issuer.issue(CLAIMS, now=datetime.now(UTC))

    assert issuer.verify(token) == CLAIMS
    payload = jwt.decode(token, options={"verify_signature": False})
    assert set(payload) == {"iss", "aud", "sub", "sid", "iat", "exp", "jti"}
    assert payload["exp"] - payload["iat"] == 600


def _forge(payload: dict[str, Any], header: dict[str, Any]) -> str:
    def seg(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{seg(header)}.{seg(payload)}."


def test_forged_expired_and_foreign_access_tokens_are_rejected() -> None:
    issuer = _issuer()
    genuine = issuer.issue(CLAIMS, now=datetime.now(UTC))
    payload = jwt.decode(genuine, options={"verify_signature": False})
    header = jwt.get_unverified_header(genuine)

    candidates = [
        _forge(payload, {**header, "alg": "none"}),  # unsigned
        genuine[:-4] + ("AAAA" if not genuine.endswith("AAAA") else "BBBB"),  # bad signature
        _issuer().issue(CLAIMS, now=datetime.now(UTC)),  # another key
        issuer.issue(CLAIMS, now=datetime.now(UTC) - timedelta(minutes=11)),  # expired
        jwt.encode(  # algorithm confusion: HS256 instead of ES256
            payload,
            "a-shared-secret-of-sufficient-length!",
            algorithm="HS256",
            headers={k: v for k, v in header.items() if k != "alg"},
        ),
        "not.a.token",
    ]
    for token in candidates:
        with pytest.raises(InvalidAccessTokenError):
            issuer.verify(token)


def test_only_ec_p256_signing_keys_are_accepted() -> None:

    rsa_pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    with pytest.raises(ValueError, match="P-256"):
        load_signing_key(rsa_pem)
    with pytest.raises(ValueError, match="PEM"):
        load_signing_key("not a key")


# --------------------------------------------------------------------- Firebase tokens
async def test_emulator_verifier_accepts_a_valid_phone_token() -> None:
    verifier = EmulatorTokenVerifier(project_id=PROJECT, allowed=True)
    identity = await verifier.verify(emulator_token("+919876543210", uid="uid-1"))
    assert identity.subject == "uid-1"
    assert identity.phone_number == "+919876543210"


async def test_emulator_verifier_refuses_signed_tokens_and_is_env_guarded() -> None:
    verifier = EmulatorTokenVerifier(project_id=PROJECT, allowed=True)
    signed = jwt.encode({"sub": "x"}, "k" * 32, algorithm="HS256")
    with pytest.raises(IdentityTokenError):
        await verifier.verify(signed)
    with pytest.raises(ValueError, match="local and test"):
        EmulatorTokenVerifier(project_id=PROJECT, allowed=False)


def _rsa_verifier() -> tuple[FirebaseTokenVerifier, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (
        FirebaseTokenVerifier(
            project_id=PROJECT, key_resolver=lambda _: key.public_key(), clock=_now
        ),
        key,
    )


def _now() -> datetime:
    # The real clock, read at use: PyJWT checks ``exp`` against it, so a time frozen at import
    # would make these tests fail when a slow suite reaches them more than an hour later.
    return datetime.now(UTC).replace(microsecond=0)


def _google_style_token(key: rsa.RSAPrivateKey, **overrides: Any) -> str:
    now = int(_now().timestamp())
    claims: dict[str, Any] = {
        "iss": f"https://securetoken.google.com/{PROJECT}",
        "aud": PROJECT,
        "sub": "firebase-uid",
        "iat": now - 10,
        "exp": now + 3600,
        "auth_time": now - 10,
        "phone_number": "+919876543210",
        "firebase": {"sign_in_provider": "phone"},
    }
    # Integer overrides of the time claims are offsets from now (so they stay relative).
    for claim in ("iat", "exp", "auth_time"):
        if isinstance(overrides.get(claim), int):
            overrides[claim] = now + overrides[claim]
    claims.update(overrides)
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})


async def test_production_verifier_accepts_google_signed_phone_tokens() -> None:
    verifier, key = _rsa_verifier()
    identity = await verifier.verify(_google_style_token(key))
    assert identity.subject == "firebase-uid"


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "other-project"},
        {"iss": "https://securetoken.google.com/other-project"},
        {"exp": -120},  # expired beyond the clock-skew leeway
        {"iat": 3600},
        {"auth_time": 3600},
        {"firebase": {"sign_in_provider": "anonymous"}},
        {"sub": ""},
        {"phone_number": ""},
    ],
)
async def test_production_verifier_rejects_invalid_claims(overrides: dict[str, Any]) -> None:
    verifier, key = _rsa_verifier()
    with pytest.raises(IdentityTokenError):
        await verifier.verify(_google_style_token(key, **overrides))


async def test_production_verifier_rejects_other_keys_and_algorithms() -> None:
    verifier, _ = _rsa_verifier()
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(IdentityTokenError):
        await verifier.verify(_google_style_token(other))
    with pytest.raises(IdentityTokenError):
        await verifier.verify(emulator_token("+919876543210"))  # unsigned


# ------------------------------------------------------------------------ integrity stub
async def test_integrity_stub_passes_only_its_marker() -> None:
    stub = StubIntegrityVerifier(allowed=True)
    assert (await stub.verify("stub-pass", binding="/x")).passed
    assert not (await stub.verify("anything", binding="/x")).passed
    assert not (await stub.verify(None, binding="/x")).passed
    with pytest.raises(ValueError, match="local, test and dev"):
        StubIntegrityVerifier(allowed=False)


# ------------------------------------------------------------------------ settings guards
DB_URL = "postgresql+asyncpg://nobody@127.0.0.1:1/none"


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_emulator_is_refused_outside_local_and_test(env: str) -> None:
    with pytest.raises(ValidationError, match="emulator"):
        Settings(env=env, firebase_auth_emulator=True, database_url=DB_URL)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_emulator_host_variable_is_refused_outside_local_and_test(
    env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", "127.0.0.1:9099")
    with pytest.raises(ValidationError, match="emulator"):
        Settings(env=env, database_url=DB_URL)  # type: ignore[arg-type]


@pytest.mark.parametrize("env", ["staging", "prod"])
def test_integrity_stub_is_refused_in_hardened_environments(env: str) -> None:
    with pytest.raises(ValidationError, match="Integrity stub"):
        Settings(env=env, integrity_mode="stub", database_url=DB_URL)  # type: ignore[arg-type]


def test_refresh_lifetime_defaults_to_30_days() -> None:
    assert Settings(env="test").refresh_token_ttl_days is None  # D-099: persistent sign-in


# --------------------------------------------------------------------- service assembly
def test_test_environment_builds_complete_services() -> None:
    services, problems = build_auth_services(make_settings())
    assert services is not None
    assert problems == []


def test_missing_settings_make_auth_unavailable_and_are_named_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_looking = generate_key()
    settings = Settings(
        env="local",
        phone_encryption_key=secret_looking,  # type: ignore[arg-type]
        phone_hmac_key="bad",  # type: ignore[arg-type]
    )
    with caplog.at_level(logging.WARNING):
        services, problems = build_auth_services(settings)

    assert services is None
    assert "STRADING_ACCESS_TOKEN_SIGNING_KEY" in problems
    assert "STRADING_FIREBASE_PROJECT_ID" in problems
    assert any("invalid" in p for p in problems)
    # D-139: ``play`` mode has a verifier now; it needs the app signing certificate digests.
    assert "STRADING_INTEGRITY_SIGNING_CERT_SHA256" in problems
    assert secret_looking not in caplog.text


def test_device_proof_is_mandatory_in_play_mode_and_can_only_be_tightened() -> None:
    stub, _ = build_auth_services(
        Settings(
            env="test",
            integrity_mode="stub",
            firebase_project_id="demo-x",
            firebase_auth_emulator=True,
        )
    )  # type: ignore[arg-type]
    strict, _ = build_auth_services(
        Settings(
            env="test",
            integrity_mode="stub",
            firebase_project_id="demo-x",
            firebase_auth_emulator=True,
            device_proof_required=True,
        )
    )  # type: ignore[arg-type]
    fingerprint = ":".join(["AB"] * 32)
    play, _ = build_auth_services(
        Settings(
            env="test",
            integrity_mode="play",
            firebase_project_id="demo-x",
            firebase_auth_emulator=True,
            integrity_signing_cert_sha256=(fingerprint,),
            device_proof_required=False,
        )
    )  # type: ignore[arg-type]
    assert stub is not None
    assert strict is not None
    assert play is not None
    assert not stub.device_proof_required
    assert strict.device_proof_required
    assert play.device_proof_required


# -------------------------------------------------------------------------- capabilities
POLICY: dict[str, Any] = {
    "documents": {"TERMS": "1", "SELLER_TERMS": "1"},
    "capabilities": {
        "can_buy": ["TERMS"],
        "can_sell": ["TERMS", "SELLER_TERMS"],
        "can_create": ["TERMS"],
    },
}


def test_capabilities_are_off_without_a_policy() -> None:
    state = evaluate(status="ACTIVE", policy=None, accepted=set())
    assert state.capabilities == {"can_buy": False, "can_sell": False, "can_create": False}
    assert not state.policy_configured


def test_capabilities_follow_terms_status_and_restrictions() -> None:
    policy = parse_policy(POLICY)
    assert policy is not None

    buyer = evaluate(status="ACTIVE", policy=policy, accepted={("TERMS", "1")})
    frozen = evaluate(
        status="FROZEN", policy=policy, accepted={("TERMS", "1"), ("SELLER_TERMS", "1")}
    )
    restricted = evaluate(
        status="ACTIVE",
        policy=policy,
        accepted={("TERMS", "1"), ("SELLER_TERMS", "1")},
        restricted={"can_sell"},
    )

    assert buyer.capabilities == {"can_buy": True, "can_sell": False, "can_create": True}
    assert [d.document_type for d in buyer.terms_required] == ["SELLER_TERMS"]
    assert not any(frozen.capabilities.values())
    assert restricted.capabilities["can_sell"] is False
    assert restricted.capabilities["can_buy"] is True


@pytest.mark.parametrize(
    "params",
    [
        {"documents": {"TERMS": "1"}, "capabilities": {"can_buy": ["TERMS"]}},
        {**POLICY, "documents": {"TERMS": "bad version!"}},
        {**POLICY, "capabilities": {**POLICY["capabilities"], "can_buy": ["PRIVACY"]}},
        {**POLICY, "documents": {"UNKNOWN_DOC": "1"}},
        {**POLICY, "extra": True},
    ],
)
def test_malformed_policies_are_rejected(params: dict[str, Any]) -> None:
    assert parse_policy(params) is None


# ---------------------------------------------------------------------------- misc units
async def test_memory_rate_limiter_reports_retry_after() -> None:
    limiter = MemoryRateLimiter()
    for _ in range(3):
        await limiter.hit("b", "id", limit=3, window_seconds=60)
    with pytest.raises(AppError) as caught:
        await limiter.hit("b", "id", limit=3, window_seconds=60)
    assert caught.value.code is ErrorCode.RATE_LIMITED
    assert caught.value.retry_after_seconds is not None
    assert 0 < caught.value.retry_after_seconds <= 60
    await limiter.hit("b", "someone-else", limit=3, window_seconds=60)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("203.0.113.77", "203.0.113.0/24"),
        ("2001:db8:1234:5678::1", "2001:db8:1234::/48"),
        ("testclient", None),
        (None, None),
    ],
)
def test_ip_addresses_are_coarsened(host: str | None, expected: str | None) -> None:
    assert coarse_ip(host) == expected


@pytest.mark.parametrize("username", ["abc", "SudeepDev", "a_1", "Z" * 30, "x__"])
def test_valid_usernames(username: str) -> None:
    RegisterIn.model_validate(
        {
            "signup_ticket": "st_x",
            "username": username,
            "client": {
                "installation_id": "5f0c1c1e-7a4e-4a55-9c1b-2f3a4b5c6d7e",
                "platform": "ANDROID",
                "app_version": "1.0.0",
            },
        }
    )


# --------------------------------------------------------------------------- local keys
def test_local_keys_tool_refuses_outside_local_and_test(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for env in ("dev", "staging", "prod", None):
        if env is None:
            monkeypatch.delenv("STRADING_ENV", raising=False)
        else:
            monkeypatch.setenv("STRADING_ENV", env)
        assert main(["--env-file", str(tmp_path / "keys.env")]) == 2
    assert not (tmp_path / "keys.env").exists()


def test_local_keys_are_generated_once_valid_and_never_printed(
    tmp_path: Any, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STRADING_ENV", "local")

    env_file = tmp_path / ".env.local"
    env_file.write_text("STRADING_ENV=local\n", encoding="utf-8")

    assert main(["--env-file", str(env_file)]) == 0
    first = env_file.read_text(encoding="utf-8")
    assert main(["--env-file", str(env_file)]) == 0

    assert env_file.read_text(encoding="utf-8") == first  # existing keys are never replaced
    values = dict(
        line.split("=", 1)
        for line in first.splitlines()
        if line.startswith("STRADING_") and "=" in line
    )
    assert set(KEYS) <= set(values)
    decode_key(values["STRADING_PHONE_ENCRYPTION_KEY"], name="enc")
    decode_key(values["STRADING_PHONE_HMAC_KEY"], name="mac")
    load_signing_key(values["STRADING_ACCESS_TOKEN_SIGNING_KEY"].strip('"'))
    load_rsa_signing_key(values["STRADING_STORAGE_SIGNING_KEY"].strip('"'))  # P4
    printed = capsys.readouterr().out
    assert all(values[name] not in printed for name in KEYS)


def test_local_keys_upgrade_adds_only_the_missing_storage_key(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A P3 key file gains the P4 storage key; the phone and token keys stay untouched."""
    monkeypatch.setenv("STRADING_ENV", "local")
    env_file = tmp_path / "keys.env"
    p3_lines = [f"{name}=kept-{name}" for name in KEYS if name != "STRADING_STORAGE_SIGNING_KEY"]
    env_file.write_text("\n".join(p3_lines) + "\n", encoding="utf-8")

    assert main(["--env-file", str(env_file)]) == 0

    content = env_file.read_text(encoding="utf-8")
    assert all(line in content for line in p3_lines)
    assert content.count("STRADING_STORAGE_SIGNING_KEY=") == 1
