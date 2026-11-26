"""Admin API entrypoint (``admin-api``, P10; §35, §59; D-013).

Run with the factory: ``uvicorn --factory strading.admin_api.main:create_admin_api_app``.

A separate service from the consumer API, with its own database role (``strading_staff``),
its own sessions and its own routes under ``/v1/admin``; the consumer API serves none of them
and the admin API serves no consumer route. Consumer tokens are never accepted here.
In every cloud environment it runs as its own Cloud Run service behind IAP, and every request
except the health probes must carry a valid IAP assertion (``staff.iap``; D-127 item 4).

It also serves the built admin web (``STRADING_ADMIN_WEB_DIST_DIR``) from the same origin, with
the security headers of ``admin_api.security`` on every response.
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.middleware import Middleware

from strading.admin_api.routes import ROUTERS
from strading.admin_api.security import AdminSecurityMiddleware, AdminWebApp
from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings
from strading.core.health import ReadinessCheck
from strading.owned.content_store import build_content_store
from strading.payments.vault import build_vault
from strading.staff.iap import IAP_NOT_REQUIRED_ENVIRONMENTS, IapMiddleware
from strading.staff.services import build_staff_services
from strading.storage.services import build_storage_services

ADMIN_API_TITLE = "STrading Admin API"


def create_admin_api_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    services, _ = build_staff_services(settings)
    storage, _ = build_storage_services(settings)
    vault = build_vault(
        None
        if settings.payment_data_encryption_key is None
        else settings.payment_data_encryption_key.get_secret_value(),
        None
        if settings.payment_data_hmac_key is None
        else settings.payment_data_hmac_key.get_secret_value(),
        generate_for_tests=settings.env == "test",
    )

    async def staff_auth_configured() -> None:
        if services is None:
            raise RuntimeError("Staff authentication is not configured.")

    app = create_app(
        settings,
        title=ADMIN_API_TITLE,
        routers=ROUTERS,
        readiness_checks=(ReadinessCheck("staff_auth", staff_auth_configured),),
        closers=(services.close,) if services is not None else (),
        interactive_docs=False,
        # Every response (errors included) gets the headers; cross-site writes stop here.
        # The security headers wrap everything (IAP refusals included); then IAP: without a valid
        # assertion no route runs (cloud environments only).
        middleware=(
            Middleware(AdminSecurityMiddleware, settings=settings),
            Middleware(
                IapMiddleware,
                required=settings.env not in IAP_NOT_REQUIRED_ENVIRONMENTS,
                verifier=services.iap if services is not None else None,
            ),
        ),
    )
    app.state.staff_services = services
    # Staff view evidence through short-lived signed URLs (P6 storage) and finalize approved
    # payments with the payment-data keys, like the order-jobs worker.
    app.state.storage_services = storage
    app.state.payment_vault = vault
    # D-155: the tutorial videos' stored files are checked (and replaced files deleted) here.
    app.state.tutorial_store = build_content_store(settings)
    if settings.admin_web_dist_dir:
        app.mount("/", AdminWebApp(settings.admin_web_dist_dir), name="admin-web")
    return app
