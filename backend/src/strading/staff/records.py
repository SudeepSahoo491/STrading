"""Shared staff-record helpers: account events, security alerts, lookups and input checks.

**Security alerts (D-082 item 3).** A recovery request, its completion or cancellation, a
password change and a sign-in from a new session are announced on every channel of the account:
the phone, both trusted Gmail accounts and the admin panel. Each alert is an append-only row per
channel plus a security-log line (masked: no phone number or address). STrading has no SMS or
email provider yet: the phone and Gmail deliveries are recorded and logged locally, and the
production delivery channel arrives with the cloud setup (P12, Q-062). The admin panel shows the
alerts and every pending recovery at once.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor
from strading.auth.phone import InvalidPhoneError, normalize_phone
from strading.core.config import Settings
from strading.core.errors import AppError, ErrorCode
from strading.core.ids import normalize_public_id, uuid7
from strading.db.models.staff import AdminSecurityAlert, AdminUser, AdminUserEvent

security_log = logging.getLogger("strading.security")

AlertChannel = Literal["PHONE", "PRIMARY_GMAIL", "SECONDARY_GMAIL", "ADMIN_PANEL"]
ALL_CHANNELS: Final[tuple[AlertChannel, ...]] = (
    "PHONE",
    "PRIMARY_GMAIL",
    "SECONDARY_GMAIL",
    "ADMIN_PANEL",
)
MAX_REASON: Final = 2000


def clean_reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned or len(cleaned) > MAX_REASON:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "A reason is required (at most 2000 characters)."
        )
    return cleaned


def normalized_phone(raw: str, settings: Settings) -> str:
    try:
        return normalize_phone(
            raw,
            default_region=settings.phone_default_region,
            allowed_regions=settings.phone_allowed_regions,
        )
    except InvalidPhoneError:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The phone number is not valid.") from None


async def record_event(
    session: AsyncSession,
    *,
    admin_user_id: uuid.UUID,
    event_type: str,
    actor: Actor,
    reason: str,
) -> None:
    await session.execute(
        pg_insert(AdminUserEvent).values(
            id=uuid7(),
            admin_user_id=admin_user_id,
            event_type=event_type,
            actor_type="STAFF" if actor.actor_type == "ADMIN" else "SYSTEM",
            actor_id=(actor.actor_id or "system")[:32],
            reason=reason[:MAX_REASON],
        )
    )


async def send_alerts(
    session: AsyncSession,
    *,
    admin_user_id: uuid.UUID,
    alert_type: str,
    channels: Iterable[AlertChannel] = ALL_CHANNELS,
    recovery_request_id: uuid.UUID | None = None,
) -> list[str]:
    sent: list[str] = []
    for channel in channels:
        await session.execute(
            pg_insert(AdminSecurityAlert).values(
                id=uuid7(),
                admin_user_id=admin_user_id,
                alert_type=alert_type,
                channel=channel,
                recovery_request_id=recovery_request_id,
            )
        )
        sent.append(channel)
    security_log.warning(
        "staff_security_alert",
        extra={"alert_type": alert_type, "channels": sent, "delivery": "LOGGED_LOCALLY"},
    )
    return sent


async def staff_by_public_id(
    session: AsyncSession, public_id: str, *, for_update: bool = False
) -> AdminUser:
    try:
        normalized = normalize_public_id(public_id, expected_prefix="STF")
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND) from None
    statement = select(AdminUser).where(AdminUser.public_id == normalized)
    if for_update:
        statement = statement.with_for_update()
    user = (await session.execute(statement)).scalar_one_or_none()
    if user is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return user


async def super_admin_exists(session: AsyncSession) -> bool:
    found = (
        await session.execute(select(AdminUser.id).where(AdminUser.role == "SUPER_ADMIN"))
    ).scalar_one_or_none()
    return found is not None
