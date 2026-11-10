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

from strading.auth.firebase import (
    EmulatorTokenVerifier,
    FirebaseTokenVerifier,
    IdentityTokenVerifier,
)
from strading.auth.integrity import IntegrityVerifier, StubIntegrityVerifier
from strading.auth.network_intel import NetworkIntelligence, UnavailableNetworkIntelligence
from strading.auth.phone import PhoneVault, decode_key, generate_key
from strading.auth.rate_limit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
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


def _integrity(settings: Settings, problems: list[str]) -> IntegrityVerifier | None:
    if settings.integrity_mode == "stub":
        return StubIntegrityVerifier(allowed=settings.env in {"local", "test", "dev"})
    # The Play Integrity API verifier needs a cloud identity and arrives in P12.
    problems.append("STRADING_INTEGRITY_MODE=play (verifier not available before P12)")
    return None


def build_auth_services(settings: Settings) -> tuple[AuthServices | None, list[str]]:
    """Return the services, or ``None`` and the list of missing or invalid settings."""
    problems: list[str] = []
    vault = _vault(settings, problems)
    issuer = _issuer(settings, problems)
    identity = _identity(settings, problems)
    integrity = _integrity(settings, problems)
    if settings.redis_url is None and not settings.emulators_allowed:
        problems.append("STRADING_REDIS_URL")

    if problems or vault is None or issuer is None or identity is None or integrity is None:
        logger.warning("auth_unavailable", extra={"missing_settings": problems})
        return None, problems
    # Created last, so a misconfigured build never leaves a Redis connection pool open.
    limiter: RateLimiter
    if settings.redis_url is not None:
        limiter = RedisRateLimiter(
            settings.redis_url.get_secret_value(),
            timeout_seconds=settings.readiness_timeout_seconds,
            iam_auth=settings.redis_iam_auth,
            ca_pem=settings.redis_ca_pem,
        )
    else:
        limiter = MemoryRateLimiter()
    return (
        AuthServices(
            settings=settings,
            vault=vault,
            access_tokens=issuer,
            identity=identity,
            integrity=integrity,
            rate_limiter=limiter,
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
