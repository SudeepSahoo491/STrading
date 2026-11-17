"""Google's attestation certificate status list, cached as its ``Cache-Control`` asks (D-139).

``https://android.googleapis.com/attestation/status`` lists the serial numbers of attestation
certificates that are ``REVOKED`` or ``SUSPENDED``. Registration checks a new chain against the
current list; the jobs worker re-checks stored chains after each refresh.

The list is public data fetched with a plain HTTPS GET (no credentials). A fetch failure keeps
the last good copy for a bounded grace period and is logged; when no copy exists at all,
registration is unavailable (``503``) rather than skipping the check.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

import requests

from strading.auth.key_attestation import parse_status_list

logger = logging.getLogger(__name__)

STATUS_URL: Final = "https://android.googleapis.com/attestation/status"
DEFAULT_MAX_AGE_SECONDS: Final = 3600
MIN_MAX_AGE_SECONDS: Final = 300
STALE_GRACE_SECONDS: Final = 24 * 3600
_MAX_BODY_BYTES: Final = 4 * 1024 * 1024
_MAX_AGE = re.compile(r"max-age=(\d+)")

Fetcher = Callable[[], tuple[Mapping[str, object], str | None]]


def http_fetch(
    url: str = STATUS_URL, *, timeout_seconds: float = 10.0
) -> tuple[Mapping[str, object], str | None]:
    """GET the list; returns (document, Cache-Control header). HTTPS only, no redirects."""
    if not url.startswith("https://"):
        raise ValueError("the status list is fetched over HTTPS only")
    with requests.get(
        url,
        headers={"Accept": "application/json"},
        timeout=timeout_seconds,
        allow_redirects=False,
        stream=True,
    ) as response:
        response.raise_for_status()
        body = response.raw.read(_MAX_BODY_BYTES + 1, decode_content=True)
        if len(body) > _MAX_BODY_BYTES:
            raise ValueError("status list too large")
        document = json.loads(body)
        if not isinstance(document, dict):
            raise TypeError("status list is not an object")
        return document, response.headers.get("Cache-Control")


def max_age_seconds(cache_control: str | None) -> int:
    if cache_control:
        match = _MAX_AGE.search(cache_control)
        if match:
            return max(MIN_MAX_AGE_SECONDS, int(match.group(1)))
    return DEFAULT_MAX_AGE_SECONDS


@dataclass(slots=True)
class _Copy:
    revoked: dict[str, str]
    fetched_at: float
    max_age: int


class AttestationStatusList:
    """A refreshing copy of the revocation map ``{serial hex: status}``."""

    def __init__(
        self,
        fetcher: Fetcher = http_fetch,
        *,
        clock: Callable[[], float] = time.monotonic,
        initial: Mapping[str, str] | None = None,
    ) -> None:
        self._fetch = fetcher
        self._clock = clock
        self._copy: _Copy | None = (
            None if initial is None else _Copy(dict(initial), clock(), DEFAULT_MAX_AGE_SECONDS)
        )
        self._lock = asyncio.Lock()

    @property
    def loaded(self) -> bool:
        return self._copy is not None

    def _fresh_copy(self) -> _Copy | None:
        copy = self._copy
        if copy is not None and self._clock() - copy.fetched_at < copy.max_age:
            return copy
        return None

    async def current(self) -> Mapping[str, str] | None:
        """The revocation map, refreshed when stale; ``None`` when nothing usable is loaded."""
        if (fresh := self._fresh_copy()) is not None:
            return fresh.revoked
        async with self._lock:
            if (fresh := self._fresh_copy()) is not None:
                return fresh.revoked
            try:
                document, cache_control = await asyncio.to_thread(self._fetch)
                revoked = parse_status_list(document)
            except Exception as exc:  # noqa: BLE001 - any failure keeps the last good copy
                logger.warning(
                    "attestation_status_refresh_failed", extra={"error_type": type(exc).__name__}
                )
                if (
                    self._copy is not None
                    and self._clock() - self._copy.fetched_at < STALE_GRACE_SECONDS
                ):
                    return self._copy.revoked
                return None
            self._copy = _Copy(revoked, self._clock(), max_age_seconds(cache_control))
            logger.info("attestation_status_refreshed", extra={"entries": len(revoked)})
            return self._copy.revoked
