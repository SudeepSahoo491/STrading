"""FastAPI application factory shared by every HTTP service (api, and admin-api since P10).

Each service passes its own settings, title and routers. The factory wires the cross-cutting
pieces identically everywhere: masked structured logging, the request context middleware,
safe exception mapping, the response envelope in OpenAPI and health endpoints.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI
from starlette.middleware import Middleware

from strading import __version__
from strading.core.config import Settings
from strading.core.envelope import ErrorEnvelope
from strading.core.errors import register_exception_handlers
from strading.core.health import Closer, ReadinessCheck, build_readiness_checks
from strading.core.health import router as health_router
from strading.core.logging_config import configure_logging
from strading.core.middleware import RequestContextMiddleware, RequestSizeLimitMiddleware
from strading.db.engine import Database
from strading.ops.wakeup import build_wake_notifier

logger = logging.getLogger(__name__)

# Documented on every operation so the OpenAPI contract shows the error envelope.
COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    422: {"model": ErrorEnvelope, "description": "Validation error."},
    500: {"model": ErrorEnvelope, "description": "Unexpected error (details are never exposed)."},
}


def _lifespan(
    settings: Settings,
    extra_checks: Sequence[ReadinessCheck],
    extra_closers: Sequence[Closer],
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db: Database | None = None
        if settings.database_url is not None:
            db = Database(
                settings.database_url.get_secret_value(),
                pool_size=settings.database_pool_size,
                cloudsql_instance=settings.cloudsql_instance,
            )
            db.notifier = build_wake_notifier(
                settings.gcp_project_id, settings.wake_topic_events, settings.wake_topic_uploads
            )
        app.state.db = db
        checks, closers = build_readiness_checks(settings, db)
        checks = [*checks, *extra_checks]
        closers = [*closers, *extra_closers]
        app.state.readiness_checks = checks
        logger.info("service_started", extra={"readiness_checks": [c.name for c in checks]})
        try:
            yield
        finally:
            for close in closers:
                await close()
            if db is not None:
                await db.dispose()
            logger.info("service_stopped")

    return lifespan


def create_app(
    settings: Settings,
    *,
    title: str,
    routers: Sequence[APIRouter] = (),
    readiness_checks: Sequence[ReadinessCheck] = (),
    closers: Sequence[Closer] = (),
    interactive_docs: bool = True,
    middleware: Sequence[Middleware] = (),
) -> FastAPI:
    """``readiness_checks`` and ``closers`` let a service add its own dependencies (for
    example the consumer API's authentication configuration) to readiness and shutdown.
    ``interactive_docs=False`` never serves ``/docs`` or ``/openapi.json`` (the admin API: its
    contract is exported offline, and its CSP would not allow the docs page anyway).
    ``middleware`` runs inside the request context (so its responses carry the request ID) and
    outside the size limit."""
    configure_logging(settings)
    docs = settings.api_docs_enabled and interactive_docs
    app = FastAPI(
        title=title,
        version=__version__,
        debug=False,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
        responses=COMMON_ERROR_RESPONSES,
        lifespan=_lifespan(settings, readiness_checks, closers),
    )
    app.state.settings = settings
    app.state.db = None
    app.state.readiness_checks = []

    register_exception_handlers(app)
    # Starlette runs the last-added middleware first: request context wraps the service's own
    # middleware, which wraps the size limit.
    app.add_middleware(RequestSizeLimitMiddleware, max_body_bytes=settings.max_request_body_bytes)
    for extra in reversed(middleware):
        app.add_middleware(extra.cls, *extra.args, **extra.kwargs)
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health_router)
    for router in routers:
        app.include_router(router)
    return app
