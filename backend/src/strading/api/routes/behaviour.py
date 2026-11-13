"""Behaviour points (PDF §21A, §31; UI_SPEC "Behaviour Points"; owner decisions D-076).

* ``GET /v1/behaviour/summary``: the caller's score ("8.0 / 10"), restriction reasons, open
  cases and the rules text.
* ``GET /v1/behaviour/history``: the caller's behaviour events, newest first.
* ``POST /v1/behaviour/help-request``: ask for help on the caller's open intervention or
  referral-accountability case (an admin restores points only after the user asks, D-076).

All three work while the account is restricted (D-076 item 3). Scores and restrictions are
server values; nothing the client sends changes them.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth
from strading.behaviour.service import BehaviourService
from strading.behaviour.views import BehaviourHistoryOut, BehaviourSummaryOut, HelpRequestOut
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode

router = APIRouter(prefix="/v1/behaviour", tags=["behaviour"])
_ERRORS = error_responses(401, 422, 503)


def behaviour_service(request: Request) -> BehaviourService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return BehaviourService(db)


Behaviour = Annotated[BehaviourService, Depends(behaviour_service)]
Cursor = Annotated[str | None, Query(max_length=200)]
Limit = Annotated[int, Query(ge=1, le=50)]


@router.get(
    "/summary",
    response_model=SuccessEnvelope[BehaviourSummaryOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def behaviour_summary(
    auth: CurrentAuth, service: Behaviour
) -> SuccessEnvelope[BehaviourSummaryOut]:
    return success(await service.summary(auth))


@router.get(
    "/history",
    response_model=SuccessEnvelope[BehaviourHistoryOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def behaviour_history(
    auth: CurrentAuth, service: Behaviour, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[BehaviourHistoryOut]:
    return success(await service.history(auth, cursor=cursor, limit=limit))


@router.post(
    "/help-request",
    response_model=SuccessEnvelope[HelpRequestOut],
    responses=error_responses(401, 409, 503),
)
async def behaviour_help_request(
    auth: CurrentAuth, service: Behaviour
) -> SuccessEnvelope[HelpRequestOut]:
    """Idempotent: asking again changes nothing."""
    return success(await service.request_help(auth))
