"""Consumer API entrypoint.

Run with the factory so settings are read at startup, not at import:
``uvicorn --factory strading.api.main:create_api_app``.

Routers: health (P1), then identity, sessions and account (P3). Later phases add theirs.
Authentication services are built once from settings. If any required setting is missing,
they are ``None``: authentication endpoints answer ``503`` and readiness fails, so a
misconfigured deployment never receives traffic.
"""

from __future__ import annotations

from fastapi import FastAPI

from strading.api.routes import account, auth
from strading.auth.services import build_auth_services
from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings
from strading.core.health import ReadinessCheck

API_TITLE = "STrading API"


def create_api_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    services, _ = build_auth_services(settings)

    async def auth_configured() -> None:
        if services is None:
            raise RuntimeError("Authentication is not configured.")

    app = create_app(
        settings,
        title=API_TITLE,
        routers=(auth.router, account.router),
        readiness_checks=(ReadinessCheck("auth", auth_configured),),
        closers=(services.close,) if services is not None else (),
    )
    app.state.auth_services = services
    return app
