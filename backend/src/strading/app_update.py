"""In-app update prompt for the website-installed customer app (owner change request #18, D-146).

The customer app is installed from the website, not a store, so nothing updates it on its own.
The remote-config key ``app.update`` (``PUBLIC_UI``; every change is a new version with who,
when and why, and an audit entry) names two Android build numbers (``versionCode``):

* ``latest_version_code``: the build on the website. An older app shows "Update available",
  which the member may postpone;
* ``minimum_version_code``: the oldest build still allowed. An older app shows "Update
  required" and nothing else until it is updated.

``GET /v1/config/public`` serves both with the website's download link (the
``customer_apk_download_url`` setting, the same file the website's button gives). The server
does not refuse old builds by itself: the prompt is guidance, and every request is still checked
on its own merits. No row, or no download link, means no prompt.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strading.runtime_config.service import APP_UPDATE_KEY

logger = logging.getLogger(__name__)

CACHE_SECONDS: Final = 30.0
_CURRENT = text("SELECT value FROM core.remote_configs_current WHERE key = :key")


@dataclass(frozen=True, slots=True)
class AppUpdate:
    latest_version_code: int
    minimum_version_code: int


async def read_app_update(session: AsyncSession) -> AppUpdate | None:
    row = (await session.execute(_CURRENT, {"key": APP_UPDATE_KEY})).one_or_none()
    if row is None or not isinstance(row.value, dict):
        return None
    latest, minimum = row.value.get("latest_version_code"), row.value.get("minimum_version_code")
    if not isinstance(latest, int) or not isinstance(minimum, int):
        return None
    return AppUpdate(latest_version_code=latest, minimum_version_code=minimum)


class AppUpdateCache:
    """The current values, read at most every ``CACHE_SECONDS`` per process."""

    def __init__(self, ttl: float = CACHE_SECONDS) -> None:
        self._ttl = ttl
        self._value: AppUpdate | None = None
        self._read_at = float("-inf")

    async def get(self, db: Any) -> AppUpdate | None:
        if db is None:
            return None
        now = time.monotonic()
        if now - self._read_at < self._ttl:
            return self._value
        try:
            async with db.transaction() as session:
                self._value = await read_app_update(session)
        except Exception:  # noqa: BLE001 - no prompt is the safe failure; the app keeps working
            logger.warning("app_update_unavailable")
            self._value = None
        self._read_at = now
        return self._value

    def clear(self) -> None:
        self._read_at = float("-inf")
