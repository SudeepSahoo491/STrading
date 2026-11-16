"""Build the authentication services from settings, failing closed.

Everything authentication needs is created once per process: the phone vault, the access
token issuer, the Firebase verifier, the Play Integrity verifier and the rate limiter. If a
required piece is missing, authentication is **unavailable**: its endpoints answer
``503 SERVICE_UNAVAILABLE`` and ``/health/ready`` fails, so a misconfigured deployment never
receives traffic. Only the names of missing settings are logged, never values.

Test runs (``STRADING_ENV=test``) may omit keys: random keys are generated for the process.
Every other environment must configure them (``local`` via ``python -m
strading.tools.local_keys``; cloud via Secret Manager/KMS, P12).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from strading.auth.attestation_status import AttestationStatusList
from strading.auth.firebase import (
    EmulatorTokenVerifier,
    FirebaseTokenVerifier,
    IdentityTokenVerifier,
)
from strading.auth.integrity import IntegrityVerifier, StubIntegrityVerifier
from strading.auth.key_attestation import Policy as AttestationPolicy
from strading.auth.key_attestation import google_roots, signing_cert_sha256_from_fingerprint
from strading.auth.network_intel import NetworkIntelligence, UnavailableNetworkIntelligence
from strading.auth.phone import PhoneVault, decode_key, generate_key
from strading.auth.play_integrity import (
    GoogleTokenDecoder,
    PlayIntegrityPolicy,
    PlayIntegrityVerifier,
    TokenDecoder,
)
from strading.auth.rate_limit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from strading.auth.replay import MemoryReplayGuard, RedisReplayGuard, ReplayGuard
from strading.auth.tokens import AccessTokenIssuer, generate_signing_key_pem, load_signing_key
from strading.core.config import Settings

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class AuthLimits:
    start_per_phone_per_hour: int
    per_ip_per_hour: int
    step_up_per_user_per_hour: int


@dataclass(slots=True)
class AuthServices:
    settings: Settings
    vault: PhoneVault
    access_tokens: AccessTokenIssuer
    identity: IdentityTokenVerifier
    integrity: IntegrityVerifier
    rate_limiter: RateLimiter
    limits: AuthLimits
    # D-139: single-use markers (proof IDs, decoded Play Integrity tokens), Google's attestation
    # status list, the Key Attestation policy and whether every request must prove possession
    # of an attested device key (``play`` mode) or only sessions that registered one (``stub``).
    replay: ReplayGuard
    attestation_status: AttestationStatusList
    attestation_policy: AttestationPolicy | None
    device_proof_required: bool
    # None: refresh tokens have no time-based expiry (D-099).
    refresh_ttl: timedelta | None
    login_nonce_ttl: timedelta
    signup_ticket_ttl: timedelta
    step_up_max_age: timedelta
    clock: Clock = utc_now
    # B5 (owner D-076): impossible-travel/ASN data source, deferred to P12 (unavailable).
    network_intel: NetworkIntelligence = field(default_factory=UnavailableNetworkIntelligence)

    async def close(self) -> None:
        await self.rate_limiter.close()
        await self.replay.close()


def _secret(value: object | None) -> str | None:
    get = getattr(value, "get_secret_value", None)
    return get() if callable(get) else None


def _vault(settings: Settings, problems: list[str]) -> PhoneVault | None:
    encryption_key = _secret(settings.phone_encryption_key)
    hmac_key = _secret(settings.phone_hmac_key)
    if encryption_key is None and hmac_key is None and settings.env == "test":
        encryption_key, hmac_key = generate_key(), generate_key()
    if encryption_key is None or hmac_key is None:
        problems.append("STRADING_PHONE_ENCRYPTION_KEY/STRADING_PHONE_HMAC_KEY")
        return None
    try:
        return PhoneVault(
            encryption_key=decode_key(encryption_key, name="STRADING_PHONE_ENCRYPTION_KEY"),
            hmac_key=decode_key(hmac_key, name="STRADING_PHONE_HMAC_KEY"),
        )
    except ValueError:
        problems.append("STRADING_PHONE_ENCRYPTION_KEY/STRADING_PHONE_HMAC_KEY (invalid)")
        return None


def _issuer(settings: Settings, problems: list[str]) -> AccessTokenIssuer | None:
    pem = _secret(settings.access_token_signing_key)
    if pem is None and settings.env == "test":
        pem = generate_signing_key_pem()
    if pem is None:
        problems.append("STRADING_ACCESS_TOKEN_SIGNING_KEY")
        return None
    try:
        key = load_signing_key(pem)
    except ValueError:
        problems.append("STRADING_ACCESS_TOKEN_SIGNING_KEY (invalid)")
        return None
    return AccessTokenIssuer(key, ttl=timedelta(seconds=settings.access_token_ttl_seconds))


def _identity(settings: Settings, problems: list[str]) -> IdentityTokenVerifier | None:
    if settings.firebase_project_id is None:
        problems.append("STRADING_FIREBASE_PROJECT_ID")
        return None
    if settings.firebase_auth_emulator:
        return EmulatorTokenVerifier(
            project_id=settings.firebase_project_id, allowed=settings.emulators_allowed
        )
    return FirebaseTokenVerifier(project_id=settings.firebase_project_id)


def _signing_digests(settings: Settings, problems: list[str]) -> frozenset[bytes] | None:
    """The accepted app signing-certificate digests (D-139). Required in ``play`` mode."""
    try:
        digests = frozenset(
            signing_cert_sha256_from_fingerprint(f) for f in settings.integrity_signing_cert_sha256
        )
    except ValueError:
        problems.append("STRADING_INTEGRITY_SIGNING_CERT_SHA256 (invalid)")
        return None
    if not digests and settings.integrity_mode == "play":
        problems.append("STRADING_INTEGRITY_SIGNING_CERT_SHA256")
        return None
    return digests


def attestation_policy(settings: Settings, digests: frozenset[bytes]) -> AttestationPolicy | None:
    """The Key Attestation policy, or ``None`` when no signing certificate is configured (then
    device registration is unavailable; in ``play`` mode the build fails closed before that)."""
    if not digests:
        return None
    return AttestationPolicy(
        trusted_root_spkis=google_roots(),
        package_name=settings.integrity_package_name,
        signing_cert_sha256=digests,
        min_os_patch_level=settings.attestation_min_os_patch_level,
    )


def _integrity(
    settings: Settings,
    *,
    replay: ReplayGuard,
    digests: frozenset[bytes],
    decoder: TokenDecoder | None,
) -> IntegrityVerifier:
    if settings.integrity_mode == "stub":
        return StubIntegrityVerifier(allowed=settings.env in {"local", "test", "dev"})
    return PlayIntegrityVerifier(
        PlayIntegrityPolicy(
            package_name=settings.integrity_package_name,
            signing_cert_sha256=digests,
            max_token_age_seconds=settings.play_integrity_max_token_age_seconds,
        ),
        decoder or GoogleTokenDecoder(settings.integrity_package_name),
        replay,
    )


def build_auth_services(
    settings: Settings,
    *,
    play_integrity_decoder: TokenDecoder | None = None,
    attestation_status: AttestationStatusList | None = None,
) -> tuple[AuthServices | None, list[str]]:
    """Return the services, or ``None`` and the list of missing or invalid settings.
    ``play_integrity_decoder`` and ``attestation_status`` are test seams (never set in the
    cloud, where Google's endpoints are called)."""
    problems: list[str] = []
    vault = _vault(settings, problems)
    issuer = _issuer(settings, problems)
    identity = _identity(settings, problems)
    digests = _signing_digests(settings, problems)
    if settings.redis_url is None and not settings.emulators_allowed:
        problems.append("STRADING_REDIS_URL")

    if problems or vault is None or issuer is None or identity is None or digests is None:
        logger.warning("auth_unavailable", extra={"missing_settings": problems})
        return None, problems
    # Created last, so a misconfigured build never leaves a Redis connection pool open.
    limiter: RateLimiter
    replay: ReplayGuard
    if settings.redis_url is not None:
        limiter = RedisRateLimiter(
            settings.redis_url.get_secret_value(),
            timeout_seconds=settings.readiness_timeout_seconds,
            iam_auth=settings.redis_iam_auth,
            ca_pem=settings.redis_ca_pem,
        )
        replay = RedisReplayGuard(
            settings.redis_url.get_secret_value(),
            timeout_seconds=settings.readiness_timeout_seconds,
            iam_auth=settings.redis_iam_auth,
            ca_pem=settings.redis_ca_pem,
        )
    else:
        limiter = MemoryRateLimiter()
        replay = MemoryReplayGuard()
    integrity = _integrity(settings, replay=replay, digests=digests, decoder=play_integrity_decoder)
    return (
        AuthServices(
            settings=settings,
            vault=vault,
            access_tokens=issuer,
            identity=identity,
            integrity=integrity,
            rate_limiter=limiter,
            replay=replay,
            attestation_status=attestation_status or AttestationStatusList(),
            attestation_policy=attestation_policy(settings, digests),
            device_proof_required=settings.integrity_mode == "play"
            or settings.device_proof_required,
            limits=AuthLimits(
                start_per_phone_per_hour=settings.auth_start_limit_per_phone_per_hour,
                per_ip_per_hour=settings.auth_limit_per_ip_per_hour,
                step_up_per_user_per_hour=settings.step_up_limit_per_user_per_hour,
            ),
            refresh_ttl=None
            if settings.refresh_token_ttl_days is None
            else timedelta(days=settings.refresh_token_ttl_days),
            login_nonce_ttl=timedelta(seconds=settings.login_nonce_ttl_seconds),
            signup_ticket_ttl=timedelta(seconds=settings.signup_ticket_ttl_seconds),
            step_up_max_age=timedelta(seconds=settings.step_up_max_age_seconds),
        ),
        [],
    )
