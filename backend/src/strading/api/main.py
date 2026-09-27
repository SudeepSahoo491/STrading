"""Consumer API entrypoint.

Run with the factory so settings are read at startup, not at import:
``uvicorn --factory strading.api.main:create_api_app``.

Routers: health (P1), identity, sessions and account (P3), products, uploads and rights (P4).
Authentication and storage services are built once from settings. If a required setting is
missing, they are ``None``: their endpoints answer ``503`` and readiness fails, so a
misconfigured deployment never receives traffic.
"""

from __future__ import annotations

from fastapi import FastAPI

from strading.api.routes import account, auth, listings, products
from strading.auth.services import build_auth_services
from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings
from strading.core.health import ReadinessCheck
from strading.storage.services import build_storage_services

API_TITLE = "STrading API"


def create_api_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    services, _ = build_auth_services(settings)
    storage, _ = build_storage_services(settings)

    async def auth_configured() -> None:
        if services is None:
            raise RuntimeError("Authentication is not configured.")

    async def storage_configured() -> None:
        if storage is None:
            raise RuntimeError("Storage is not configured.")

    app = create_app(
        settings,
        title=API_TITLE,
        routers=(auth.router, account.router, products.router, listings.router),
        readiness_checks=(
            ReadinessCheck("auth", auth_configured),
            ReadinessCheck("storage", storage_configured),
        ),
        closers=(services.close,) if services is not None else (),
    )
    app.state.auth_services = services
    app.state.storage_services = storage
    return app
