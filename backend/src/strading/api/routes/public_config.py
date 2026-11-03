"""``/v1/config/public``: what the app must know before anything else (PDF §39; D-119 item 5).

Only the maintenance state for now (the other §39 keys stay open, Q-063). No sign-in is needed:
the app reads it at launch, before a session exists. It is served from the same few-second
cache the maintenance middleware uses, so traffic here never reaches the database more often.
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request

from strading.api.routes.schemas import error_responses
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.maintenance import MaintenanceCache

router = APIRouter(prefix="/v1", tags=["config"])


class MaintenanceOut(StrictModel):
    active: bool
    message: str | None
    since: datetime | None


class PublicConfigOut(StrictModel):
    maintenance: MaintenanceOut


@router.get(
    "/config/public",
    response_model=SuccessEnvelope[PublicConfigOut],
    responses=error_responses(503),
)
async def public_config(request: Request) -> SuccessEnvelope[PublicConfigOut]:
    cache: MaintenanceCache = request.app.state.maintenance_cache
    state = await cache.get(request.app.state.db)
    return success(
        PublicConfigOut(
            maintenance=MaintenanceOut(
                active=state.active, message=state.message, since=state.since
            )
        )
    )
