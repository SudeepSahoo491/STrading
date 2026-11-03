"""Maintenance mode (PDF §39; Q-063 in part; owner decision D-119 item 5).

**Where it lives.** The remote-config key ``platform.maintenance`` (``PUBLIC_UI``): every change is
a new version with who, when and why, and an audit entry (``runtime_config``). SUPER_ADMIN switches
it from the admin API with step-up. No row means off.

**What it blocks.** The consumer API refuses new business with ``503 MAINTENANCE_MODE`` and the
SUPER_ADMIN's message. Reads stay open, and so do the writes that finish what is already running:
sign-in and sign-out, an open order's evidence, cancellation and help request, review-case and
refund evidence, Customer Care, reports, Message Box read marks and opening owned items. Starting
something new is refused: a new order, listing, product, upload, payment destination, review,
milestone claim or account. Workers keep running, so a buyer's 29 minutes and a seller's deadline
never pass while the buyer or seller is unable to act. The admin API is never affected, so a
SUPER_ADMIN can always switch it off.

**Failure.** The state is cached for a few seconds. If it cannot be read, the API stays open and
logs the failure: maintenance is the SUPER_ADMIN's choice, not a safety control, and a database
that cannot be read refuses the requests anyway.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.types import ASGIApp, Receive, Scope, Send

from strading.core.envelope import error_response
from strading.core.errors import ErrorCode, status_for
from strading.runtime_config.service import MAINTENANCE_KEY

logger = logging.getLogger(__name__)

CACHE_SECONDS: Final = 5.0
DEFAULT_MESSAGE: Final = "STrading is under maintenance. Please try again later."
_SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
_ID = r"[A-Za-z0-9_-]+"
# Writes that finish what is already running stay open (see the module docstring).
_ALLOWED_WRITES: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/v1/auth/(start|verify|refresh|logout|step-up|referral-preview)$",
        rf"^/v1/auth/sessions/{_ID}$",
        rf"^/v1/orders/{_ID}/(buyer-payment-evidence|seller-payment-evidence|evidence-uploads"
        r"|cancel|payment-not-received|verification/request)$",
        rf"^/v1/payment-review-cases/{_ID}/(additional-evidence|evidence-uploads)$",
        rf"^/v1/refunds/{_ID}/(evidence|evidence-uploads)$",
        r"^/v1/support/(attachment-uploads|tickets)$",
        rf"^/v1/support/tickets/{_ID}/(messages|replies/read)$",
        rf"^/v1/notifications/{_ID}/read$",
        rf"^/v1/owned-items/{_ID}/(delivery-receipt|open-session|sync-access)$",
        rf"^/v1/products/{_ID}/report$",
        r"^/v1/behaviour/help-request$",
    )
)
_CURRENT = text("SELECT value, created_at FROM core.remote_configs_current WHERE key = :key")


@dataclass(frozen=True, slots=True)
class MaintenanceState:
    active: bool
    message: str | None
    since: datetime | None


OFF: Final = MaintenanceState(False, None, None)


def write_allowed(method: str, path: str) -> bool:
    """Whether a consumer request may run while maintenance is on."""
    if method.upper() in _SAFE_METHODS:
        return True
    return any(pattern.match(path) for pattern in _ALLOWED_WRITES)


async def read_maintenance(session: AsyncSession) -> MaintenanceState:
    row = (await session.execute(_CURRENT, {"key": MAINTENANCE_KEY})).one_or_none()
    if row is None or not isinstance(row.value, dict) or not row.value.get("active"):
        return OFF
    message = str(row.value.get("message") or "").strip() or DEFAULT_MESSAGE
    return MaintenanceState(True, message, row.created_at)


class MaintenanceCache:
    """The current state, read at most every ``CACHE_SECONDS`` per process."""

    def __init__(self, ttl: float = CACHE_SECONDS) -> None:
        self._ttl = ttl
        self._state = OFF
        self._read_at = float("-inf")

    async def get(self, db: Any) -> MaintenanceState:
        if db is None:
            return OFF
        now = time.monotonic()
        if now - self._read_at < self._ttl:
            return self._state
        try:
            async with db.transaction() as session:
                self._state = await read_maintenance(session)
        except Exception:  # noqa: BLE001 - fail open, see the module docstring
            logger.warning("maintenance_state_unavailable")
            self._state = OFF
        self._read_at = now
        return self._state

    def clear(self) -> None:
        """Forget the cached state; the next request reads it again."""
        self._read_at = float("-inf")


class MaintenanceMiddleware:
    """Refuses new business on the consumer API while maintenance is on (pure ASGI)."""

    def __init__(self, app: ASGIApp, *, cache: MaintenanceCache) -> None:
        self.app = app
        self.cache = cache

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or write_allowed(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return
        app = scope.get("app")
        state = await self.cache.get(getattr(getattr(app, "state", None), "db", None))
        if not state.active:
            await self.app(scope, receive, send)
            return
        code = ErrorCode.MAINTENANCE_MODE
        response = error_response(
            status_code=status_for(code), code=code, message=state.message or DEFAULT_MESSAGE
        )
        await response(scope, receive, send)
