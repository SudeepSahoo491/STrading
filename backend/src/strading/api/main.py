"""Consumer API entrypoint.

Run with the factory so settings are read at startup, not at import:
``uvicorn --factory strading.api.main:create_api_app``.
Phase 1 exposes only the health endpoints; ``/v1`` business routers arrive in later phases.
"""

from __future__ import annotations

from fastapi import FastAPI

from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings

API_TITLE = "STrading API"


def create_api_app(settings: Settings | None = None) -> FastAPI:
    return create_app(settings or get_settings(), title=API_TITLE)
