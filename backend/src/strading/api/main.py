"""Consumer API entrypoint.

Run with the factory so settings are read at startup, not at import:
``uvicorn --factory strading.api.main:create_api_app``.

Routers: health (P1), identity, sessions and account (P3), products, uploads and rights (P4),
listings (P5), orders, payment evidence and payment destinations (P6), referrals and the TEAM
tab, Owned Things, licences and certificates, and reward display (P7).
Authentication and storage services are built once from settings. If a required setting is
missing, they are ``None``: their endpoints answer ``503`` and readiness fails, so a
misconfigured deployment never receives traffic.
"""

from __future__ import annotations

from fastapi import FastAPI

from strading.api.routes import (
    account,
    auth,
    behaviour,
    licences,
    listings,
    notifications,
    orders,
    owned,
    payment_destinations,
    products,
    referrals,
    refunds,
    reports,
    reviews,
    rewards,
    support,
)
from strading.auth.services import build_auth_services
from strading.core.app_factory import create_app
from strading.core.config import Settings, get_settings
from strading.core.health import ReadinessCheck
from strading.owned.content_store import build_content_store
from strading.payments.vault import build_vault
from strading.storage.services import build_storage_services

API_TITLE = "STrading API"


def create_api_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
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

    app = create_app(
        settings,
        title=API_TITLE,
        routers=(
            auth.router,
            account.router,
            products.router,
            listings.router,
            orders.router,
            payment_destinations.router,
            referrals.router,
            owned.router,
            licences.router,
            rewards.router,
            behaviour.router,
            reports.router,
            support.router,
            notifications.router,
            refunds.router,
            reviews.router,
        ),
        readiness_checks=(
            ReadinessCheck("auth", auth_configured),
            ReadinessCheck("storage", storage_configured),
            ReadinessCheck("payment_data", payment_data_configured),
        ),
        closers=(services.close,) if services is not None else (),
    )
    app.state.auth_services = services
    app.state.storage_services = storage
    app.state.payment_vault = vault
    # Owned Things content (D-071): local/test read the storage emulator; the cloud identity
    # arrives in P12, until then content answers 503 there (fail closed).
    app.state.content_store = build_content_store(settings)
    return app
