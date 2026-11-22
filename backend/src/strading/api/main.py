"""Consumer API entrypoint.

Run with the factory so settings are read at startup, not at import:
``uvicorn --factory strading.api.main:create_api_app``.

Routers: health (P1), identity, sessions and account (P3), products, uploads and rights (P4),
listings (P5), orders, payment evidence and payment destinations (P6), referrals and the TEAM
tab, Owned Things, licences and certificates, and reward display (P7). Maintenance mode
(D-119): the public configuration and the middleware that refuses new business while it is on.
Authentication and storage services are built once from settings. If a required setting is
missing, they are ``None``: their endpoints answer ``503`` and readiness fails, so a
misconfigured deployment never receives traffic.
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.middleware import Middleware

from strading.api.routes import (
    account,
    auth,
    behaviour,
    customer_auth,
    device,
    legal,
    licences,
    listings,
    notifications,
    orders,
    owned,
    payment_destinations,
    products,
    promotions,
    public_config,
    public_site,
    referrals,
    refunds,
    reports,
    reviews,
    rewards,
    support,
)
from strading.api.web_cors import WebCorsMiddleware
from strading.app_update import AppUpdateCache
from strading.auth.services import build_auth_services
from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings
from strading.core.health import ReadinessCheck
from strading.customer_auth import passwords
from strading.maintenance import MaintenanceCache, MaintenanceMiddleware
from strading.owned.content_store import build_content_store
from strading.payments.vault import build_vault
from strading.storage.services import build_storage_services

API_TITLE = "STrading API"


def create_api_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # F6: bound password hashing to what this container can hold.
    passwords.configure_hash_capacity(
        cpu_limit=settings.container_cpu_limit,
        memory_limit_mib=settings.container_memory_limit_mib,
        waiting_per_worker=settings.password_hash_waiting_per_worker,
    )
    services, _ = build_auth_services(settings)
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

    async def auth_configured() -> None:
        if services is None:
            raise RuntimeError("Authentication is not configured.")

    async def storage_configured() -> None:
        if storage is None:
            raise RuntimeError("Storage is not configured.")

    async def payment_data_configured() -> None:
        if vault is None:
            raise RuntimeError("Payment data keys are not configured.")

    maintenance = MaintenanceCache()
    app = create_app(
        settings,
        title=API_TITLE,
        middleware=(
            Middleware(MaintenanceMiddleware, cache=maintenance),
            # Outside maintenance: a website preflight is answered before anything else runs.
            Middleware(WebCorsMiddleware, origins=settings.public_site_cors_origins),
        ),
        routers=(
            public_config.router,
            auth.router,
            device.router,
            account.router,
            legal.router,
            products.router,
            listings.router,
            orders.router,
            payment_destinations.router,
            referrals.router,
            owned.router,
            licences.router,
            rewards.router,
            promotions.router,
            behaviour.router,
            reports.router,
            support.router,
            notifications.router,
            refunds.router,
            reviews.router,
            # The customer website (D-133) is one feature behind one switch: its pages and its
            # /v1/web/auth/* routes exist only when STRADING_PUBLIC_SITE_ENABLED is true. Off or
            # unset, none of them is registered, so they answer 404 like any unknown path.
            *((customer_auth.router, public_site.router) if settings.public_site_enabled else ()),
        ),
        readiness_checks=(
            ReadinessCheck("auth", auth_configured),
            ReadinessCheck("storage", storage_configured),
            ReadinessCheck("payment_data", payment_data_configured),
        ),
        closers=(services.close,) if services is not None else (),
    )
    app.state.maintenance_cache = maintenance
    app.state.app_update_cache = AppUpdateCache()  # change request #18 (D-146)
    app.state.auth_services = services
    app.state.storage_services = storage
    app.state.payment_vault = vault
    # Owned Things content (D-071): local/test read the storage emulator; the cloud identity
    # arrives in P12, until then content answers 503 there (fail closed).
    app.state.content_store = build_content_store(settings)
    return app
