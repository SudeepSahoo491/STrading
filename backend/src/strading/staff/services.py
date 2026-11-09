"""Build the staff services from settings, failing closed (like ``auth.services``).

The admin API needs: the phone vault (the staff phone is protected exactly like a consumer
phone, D-027, and staff reveal a user's phone through it), the staff secret vault (authenticator
secrets), the Firebase verifier for phone OTP and Google sign-in (D-082), the shared rate limiter
and the IAP check. If a piece is missing, staff authentication is **unavailable**: its endpoints
answer ``503`` and readiness fails, so a misconfigured admin API never receives traffic. Only
the names of missing settings are logged, never values.

**IAP (D-013, D-127 item 4).** In every cloud environment (DEV included, the same as STAGING)
Identity-Aware Proxy sits in front of the admin host and ``staff.iap`` verifies its signed header
on every request. Without ``STRADING_ADMIN_IAP_AUDIENCE`` staff authentication is unavailable
(fail closed). Local and test runs have no IAP.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from strading.auth.firebase import EmulatorTokenVerifier, FirebaseTokenVerifier
from strading.auth.phone import PhoneVault, decode_key, generate_key
from strading.auth.rate_limit import MemoryRateLimiter, RateLimiter, RedisRateLimiter
from strading.core.config import Settings
from strading.staff.crypto import StaffSecretVault
from strading.staff.iap import IAP_NOT_REQUIRED_ENVIRONMENTS, IapVerifier

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(slots=True)
class StaffServices:
    settings: Settings
    vault: PhoneVault
    secrets: StaffSecretVault
    identity: EmulatorTokenVerifier | FirebaseTokenVerifier
    rate_limiter: RateLimiter
    idle_timeout: timedelta
    absolute_lifetime: timedelta
    step_up_max_age: timedelta
    flow_ttl: timedelta
    android_session_lifetime: timedelta = timedelta(hours=12)
    android_access_ttl: timedelta = timedelta(minutes=10)
    android_refresh_grace: timedelta = timedelta(seconds=60)
    iap: IapVerifier | None = None
    clock: Clock = utc_now

    @property
    def iap_required(self) -> bool:
        return self.settings.env not in IAP_NOT_REQUIRED_ENVIRONMENTS

    async def close(self) -> None:
        await self.rate_limiter.close()


def _secret(value: object | None) -> str | None:
    get = getattr(value, "get_secret_value", None)
    return get() if callable(get) else None


def _keys(settings: Settings, problems: list[str]) -> tuple[PhoneVault, StaffSecretVault] | None:
    phone_key = _secret(settings.phone_encryption_key)
    phone_hmac = _secret(settings.phone_hmac_key)
    staff_key = _secret(settings.staff_secret_encryption_key)
    if settings.env == "test":
        if phone_key is None and phone_hmac is None:
            phone_key, phone_hmac = generate_key(), generate_key()
        staff_key = staff_key or generate_key()
    if phone_key is None or phone_hmac is None:
        problems.append("STRADING_PHONE_ENCRYPTION_KEY/STRADING_PHONE_HMAC_KEY")
    if staff_key is None:
        problems.append("STRADING_STAFF_SECRET_ENCRYPTION_KEY")
    if phone_key is None or phone_hmac is None or staff_key is None:
        return None
    try:
        vault = PhoneVault(
            encryption_key=decode_key(phone_key, name="STRADING_PHONE_ENCRYPTION_KEY"),
            hmac_key=decode_key(phone_hmac, name="STRADING_PHONE_HMAC_KEY"),
        )
        staff = StaffSecretVault(decode_key(staff_key, name="STRADING_STAFF_SECRET_ENCRYPTION_KEY"))
    except ValueError:
        problems.append("staff or phone keys (invalid)")
        return None
    return vault, staff


def build_staff_services(settings: Settings) -> tuple[StaffServices | None, list[str]]:
    """Return the services, or ``None`` and the list of missing or invalid settings."""
    problems: list[str] = []
    keys = _keys(settings, problems)
    identity: EmulatorTokenVerifier | FirebaseTokenVerifier | None = None
    if settings.firebase_project_id is None:
        problems.append("STRADING_FIREBASE_PROJECT_ID")
    elif settings.firebase_auth_emulator:
        identity = EmulatorTokenVerifier(
            project_id=settings.firebase_project_id, allowed=settings.emulators_allowed
        )
    else:
        identity = FirebaseTokenVerifier(project_id=settings.firebase_project_id)
    if settings.redis_url is None and not settings.emulators_allowed:
        problems.append("STRADING_REDIS_URL")
    iap: IapVerifier | None = None
    if settings.env not in IAP_NOT_REQUIRED_ENVIRONMENTS:
        if settings.admin_iap_audience is None:
            problems.append("STRADING_ADMIN_IAP_AUDIENCE")
        else:
            iap = IapVerifier(audience=settings.admin_iap_audience)
    if problems or keys is None or identity is None:
        logger.warning("staff_auth_unavailable", extra={"missing_settings": problems})
        return None, problems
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
    vault, staff = keys
    return (
        StaffServices(
            settings=settings,
            vault=vault,
            secrets=staff,
            identity=identity,
            rate_limiter=limiter,
            idle_timeout=timedelta(seconds=settings.admin_session_idle_seconds),
            absolute_lifetime=timedelta(seconds=settings.admin_session_absolute_seconds),
            step_up_max_age=timedelta(seconds=settings.admin_step_up_max_age_seconds),
            flow_ttl=timedelta(seconds=settings.admin_flow_ttl_seconds),
            android_session_lifetime=timedelta(seconds=settings.admin_android_session_seconds),
            android_access_ttl=timedelta(seconds=settings.admin_android_access_ttl_seconds),
            android_refresh_grace=timedelta(seconds=settings.admin_android_refresh_grace_seconds),
            iap=iap,
        ),
        [],
    )
