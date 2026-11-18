"""``/v1/config/public``: what the app must know before anything else (PDF §39; D-119 item 5).

The maintenance state and the in-app update prompt (owner change request #18, D-146); the other
§39 keys stay open (Q-063). No sign-in is needed: the app reads it at launch, before a session
exists. Both come from short per-process caches, so traffic here rarely reaches the database.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request

from strading.api.routes.schemas import error_responses
from strading.app_update import AppUpdateCache
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.maintenance import MaintenanceCache

router = APIRouter(prefix="/v1", tags=["config"])


class MaintenanceOut(StrictModel):
    active: bool
    message: str | None
    since: datetime | None


class AppUpdateOut(StrictModel):
    """The customer app's update prompt: Android build numbers (``versionCode``)."""

    latest_version_code: int
    minimum_version_code: int
    download_url: str


class PublicConfigOut(StrictModel):
    maintenance: MaintenanceOut
    # ``null`` when no update is published or the environment has no download link.
    app_update: AppUpdateOut | None = None


@router.get(
    "/config/public",
    response_model=SuccessEnvelope[PublicConfigOut],
    responses=error_responses(503),
)
async def public_config(request: Request) -> SuccessEnvelope[PublicConfigOut]:
    cache: MaintenanceCache = request.app.state.maintenance_cache
    state = await cache.get(request.app.state.db)
    update_cache: AppUpdateCache = request.app.state.app_update_cache
    update = await update_cache.get(request.app.state.db)
    download_url = request.app.state.settings.customer_apk_download_url
    return success(
        PublicConfigOut(
            maintenance=MaintenanceOut(
                active=state.active, message=state.message, since=state.since
            ),
            app_update=None
            if update is None or not download_url
            else AppUpdateOut(
                latest_version_code=update.latest_version_code,
                minimum_version_code=update.minimum_version_code,
                download_url=download_url,
            ),
        )
    )
