"""Read and change runtime configuration (PDF §12, §39, §89; D-032; A-004, A-005).

Every change appends a new version and an audit entry in the same transaction; nothing is
ever updated in place. Concurrent changes to the same key are serialized with a
transaction-scoped advisory lock, so version numbers never collide.

Rules enforced here (independent of who calls):
* only known flags and config keys can be written, each with a fixed config class;
* a reason is mandatory;
* enabling ``FEATURE_FLAG_POOLED_RESALE_CAPACITY`` in ``prod`` needs a legal-approval
  reference (D-032);
* ``resale_capacity.model`` is ``ITEM_BOUND`` or ``POOLED``, and ``POOLED`` is only possible
  while the pooled flag is on; the flag cannot be switched off while the model is ``POOLED``.
  The system never silently chooses between the models (CLAUDE.md).
* Missing flags read as ``False`` (fail closed).

Who may call these (SUPER_ADMIN with step-up for security config, FINANCE/ADMIN + SUPER_ADMIN
approval for economic config) is enforced by the admin API in P3/P10.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Final

from sqlalchemy import func, insert, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.audit.writer import Actor, record_audit
from strading.db.models.runtime_config import FeatureFlag, PolicyVersion, RemoteConfig

POOLED_CAPACITY_FLAG: Final = "FEATURE_FLAG_POOLED_RESALE_CAPACITY"
EXTERNAL_PAYMENT_FLAG: Final = "FEATURE_FLAG_EXTERNAL_PAYMENT_PROVIDER"
KNOWN_FLAGS: Final = frozenset({POOLED_CAPACITY_FLAG, EXTERNAL_PAYMENT_FLAG})

CAPACITY_MODEL_KEY: Final = "resale_capacity.model"
CAPACITY_MODELS: Final = frozenset({"ITEM_BOUND", "POOLED"})
MAINTENANCE_KEY: Final = "platform.maintenance"  # D-119
MAINTENANCE_MESSAGE_MAX: Final = 300
APP_UPDATE_KEY: Final = "app.update"  # owner change request #18, D-146
_APP_UPDATE_FIELDS: Final = frozenset({"latest_version_code", "minimum_version_code"})
APP_VERSION_CODE_MAX: Final = 2_100_000_000  # Android's versionCode limit
COMMUNITY_LINK_KEY: Final = "support.community_link"  # owner D-155: the app's Telegram button
_COMMUNITY_LINK: Final = re.compile(r"^https://t\.me/[A-Za-z0-9_+/-]{2,100}$")


class RuntimeConfigError(ValueError):
    """A configuration change was rejected. The message is safe to show to staff."""


def _validate_capacity_model(value: Any) -> None:
    if value not in CAPACITY_MODELS:
        raise RuntimeConfigError("resale_capacity.model must be ITEM_BOUND or POOLED.")


def _validate_maintenance(value: Any) -> None:
    """``{"active": bool, "message": str}``; switching on needs the message users will see."""
    if not isinstance(value, dict) or set(value) != {"active", "message"}:
        raise RuntimeConfigError("platform.maintenance is {active, message}.")
    active, message = value["active"], value["message"]
    if not isinstance(active, bool) or not isinstance(message, str):
        raise RuntimeConfigError("platform.maintenance is {active, message}.")
    if len(message) > MAINTENANCE_MESSAGE_MAX:
        raise RuntimeConfigError("The maintenance message is at most 300 characters.")
    if active and not message.strip():
        raise RuntimeConfigError("Write the message users will see during maintenance.")


def _validate_app_update(value: Any) -> None:
    """``{"latest_version_code": int, "minimum_version_code": int}``, minimum <= latest."""
    message = "app.update is {latest_version_code, minimum_version_code}, whole build numbers."
    if not isinstance(value, dict) or set(value) != _APP_UPDATE_FIELDS:
        raise RuntimeConfigError(message)
    latest, minimum = value["latest_version_code"], value["minimum_version_code"]
    for number in (latest, minimum):
        if isinstance(number, bool) or not isinstance(number, int):
            raise RuntimeConfigError(message)
        if not 1 <= number <= APP_VERSION_CODE_MAX:
            raise RuntimeConfigError("Build numbers are between 1 and 2100000000.")
    if minimum > latest:
        raise RuntimeConfigError("The minimum build cannot be newer than the latest build.")


def _validate_community_link(value: Any) -> None:
    if not isinstance(value, str) or not _COMMUNITY_LINK.fullmatch(value):
        raise RuntimeConfigError("support.community_link is a Telegram link (https://t.me/...).")


# key -> (config class, validator)
KNOWN_REMOTE_CONFIGS: Final[dict[str, tuple[str, Callable[[Any], None]]]] = {
    CAPACITY_MODEL_KEY: ("ECONOMIC", _validate_capacity_model),
    MAINTENANCE_KEY: ("PUBLIC_UI", _validate_maintenance),
    APP_UPDATE_KEY: ("PUBLIC_UI", _validate_app_update),
    COMMUNITY_LINK_KEY: ("PUBLIC_UI", _validate_community_link),
}

_FLAGS_CURRENT = text("SELECT value FROM core.feature_flags_current WHERE key = :key")
_REMOTE_CURRENT = text("SELECT value FROM core.remote_configs_current WHERE key = :key")
_POLICY_CURRENT = text(
    "SELECT version, params FROM core.policy_versions_current WHERE policy_key = :key"
)


async def _lock_key(session: AsyncSession, namespace: str, key: str) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"{namespace}:{key}"}
    )


def _require_reason(reason: str) -> str:
    cleaned = reason.strip()
    if not cleaned:
        raise RuntimeConfigError("A reason is required for every configuration change.")
    return cleaned


async def get_flag(session: AsyncSession, key: str) -> bool:
    value = (await session.execute(_FLAGS_CURRENT, {"key": key})).scalar_one_or_none()
    return bool(value) if value is not None else False


async def get_remote_config(session: AsyncSession, key: str) -> Any:
    return (await session.execute(_REMOTE_CURRENT, {"key": key})).scalar_one_or_none()


async def get_current_policy(
    session: AsyncSession, policy_key: str
) -> tuple[int, dict[str, Any]] | None:
    row = (await session.execute(_POLICY_CURRENT, {"key": policy_key})).one_or_none()
    return None if row is None else (int(row.version), dict(row.params))


async def get_policy_version(
    session: AsyncSession, policy_key: str, version: int
) -> dict[str, Any] | None:
    """One historical policy version (a transaction applies the version it snapshotted)."""
    params = (
        await session.execute(
            select(PolicyVersion.params).where(
                PolicyVersion.policy_key == policy_key, PolicyVersion.version == version
            )
        )
    ).scalar_one_or_none()
    return None if params is None else dict(params)


async def set_flag(
    session: AsyncSession,
    *,
    key: str,
    value: bool,
    actor: Actor,
    reason: str,
    environment: str,
    legal_approval_ref: str | None = None,
) -> int:
    """Append a new flag version and its audit entry. Returns the new version."""
    if key not in KNOWN_FLAGS:
        raise RuntimeConfigError(f"Unknown feature flag: {key}")
    reason = _require_reason(reason)
    await _lock_key(session, "flag", key)
    if key == POOLED_CAPACITY_FLAG:
        if value and environment == "prod" and not (legal_approval_ref or "").strip():
            raise RuntimeConfigError(
                "Enabling pooled resale capacity in production needs a legal-approval reference."
            )
        if not value:
            await _lock_key(session, "remote", CAPACITY_MODEL_KEY)
        if not value and await get_remote_config(session, CAPACITY_MODEL_KEY) == "POOLED":
            raise RuntimeConfigError(
                "Switch resale_capacity.model back to ITEM_BOUND before disabling the flag."
            )

    current = await get_flag(session, key)
    version = await _next_version(session, FeatureFlag.version, FeatureFlag.key == key)
    await session.execute(
        insert(FeatureFlag).values(
            key=key,
            version=version,
            value=value,
            changed_by=actor.actor_id or actor.actor_type,
            reason=reason,
            legal_approval_ref=legal_approval_ref,
        )
    )
    await record_audit(
        session,
        actor=actor,
        action="feature_flag.set",
        resource_type="feature_flag",
        resource_id=key,
        before={"value": current},
        after={"version": version, "value": value, "legal_approval_ref": legal_approval_ref},
        reason=reason,
    )
    return version


async def set_remote_config(
    session: AsyncSession,
    *,
    key: str,
    value: Any,
    actor: Actor,
    reason: str,
    effective_from: datetime | None = None,
) -> int:
    """Append a new remote-config version and its audit entry. Returns the new version."""
    known = KNOWN_REMOTE_CONFIGS.get(key)
    if known is None:
        raise RuntimeConfigError(f"Unknown remote config key: {key}")
    config_class, validate = known
    reason = _require_reason(reason)
    validate(value)
    if key == CAPACITY_MODEL_KEY:
        # Lock order is always pooled flag -> capacity model (set_flag uses the same order).
        await _lock_key(session, "flag", POOLED_CAPACITY_FLAG)
    await _lock_key(session, "remote", key)
    pooled_requested = key == CAPACITY_MODEL_KEY and value == "POOLED"
    if pooled_requested and not await get_flag(session, POOLED_CAPACITY_FLAG):
        raise RuntimeConfigError(
            "POOLED capacity requires FEATURE_FLAG_POOLED_RESALE_CAPACITY to be enabled."
        )

    current = await get_remote_config(session, key)
    version = await _next_version(session, RemoteConfig.version, RemoteConfig.key == key)
    values: dict[str, Any] = {
        "key": key,
        "version": version,
        "value": value,
        "config_class": config_class,
        "changed_by": actor.actor_id or actor.actor_type,
        "reason": reason,
    }
    if effective_from is not None:
        values["effective_from"] = effective_from
    await session.execute(insert(RemoteConfig).values(**values))
    await record_audit(
        session,
        actor=actor,
        action="remote_config.set",
        resource_type="remote_config",
        resource_id=key,
        before={"value": current},
        after={"version": version, "value": value, "config_class": config_class},
        reason=reason,
    )
    return version


async def publish_policy_version(
    session: AsyncSession,
    *,
    policy_key: str,
    params: Mapping[str, Any],
    effective_from: datetime,
    actor: Actor,
    reason: str,
) -> int:
    """Append a new policy version (snapshotted later by each transaction, §89)."""
    reason = _require_reason(reason)
    await _lock_key(session, "policy", policy_key)
    version = await _next_version(
        session, PolicyVersion.version, PolicyVersion.policy_key == policy_key
    )
    await session.execute(
        insert(PolicyVersion).values(
            policy_key=policy_key,
            version=version,
            params=dict(params),
            effective_from=effective_from,
            approved_by=actor.actor_id or actor.actor_type,
            reason=reason,
        )
    )
    await record_audit(
        session,
        actor=actor,
        action="policy.publish",
        resource_type="policy",
        resource_id=policy_key,
        after={
            "version": version,
            "params": dict(params),
            "effective_from": effective_from.isoformat(),
        },
        reason=reason,
    )
    return version


async def _next_version(session: AsyncSession, column: Any, condition: Any) -> int:
    latest: int | None = (
        await session.execute(select(func.max(column)).where(condition))
    ).scalar_one()
    return int(latest or 0) + 1
