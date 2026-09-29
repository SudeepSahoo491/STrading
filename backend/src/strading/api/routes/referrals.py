"""The TEAM tab and referral read APIs (PDF §19, §29; owner decision D-069).

All endpoints need a bearer token and answer only about the caller as referrer. There is no
endpoint that records, edits or reassigns a referral: attribution happens only at sign-up
(``/v1/auth/referral-preview`` and ``/v1/auth/register``), and commissions are created and
confirmed only by the backend (§56 finalization and the order-jobs worker).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import CurrentAuth
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.referrals.service import ReferralService
from strading.referrals.views import (
    CommissionListOut,
    LevelAListOut,
    LevelBListOut,
    ReferralCodeOut,
    ReferralDashboardOut,
    TeamOut,
)

router = APIRouter(prefix="/v1", tags=["referrals"])
_ERRORS = error_responses(401, 422, 503)


def referral_service(request: Request) -> ReferralService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return ReferralService(db, request.app.state.settings)


Referrals = Annotated[ReferralService, Depends(referral_service)]
Cursor = Annotated[str | None, Query(max_length=200)]
Limit = Annotated[int, Query(ge=1, le=50)]


@router.get("/referral/code", response_model=SuccessEnvelope[ReferralCodeOut], responses=_ERRORS)
async def referral_code(auth: CurrentAuth, service: Referrals) -> SuccessEnvelope[ReferralCodeOut]:
    """The caller's code and the App Link that carries it (§29 "Share referral link")."""
    return success(await service.code(auth))


@router.get(
    "/referral/dashboard", response_model=SuccessEnvelope[ReferralDashboardOut], responses=_ERRORS
)
async def referral_dashboard(
    auth: CurrentAuth, service: Referrals
) -> SuccessEnvelope[ReferralDashboardOut]:
    return success(await service.dashboard(auth))


@router.get("/team", response_model=SuccessEnvelope[TeamOut], responses=_ERRORS)
async def team(auth: CurrentAuth, service: Referrals) -> SuccessEnvelope[TeamOut]:
    """The TEAM tab (§29): the code, the share link and the dashboard cards."""
    return success(await service.team(auth))


@router.get("/referral/level-a", response_model=SuccessEnvelope[LevelAListOut], responses=_ERRORS)
async def level_a(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[LevelAListOut]:
    """Direct referrals: username, eligible purchases and the caller's own commission."""
    return success(await service.level_a(auth, cursor=cursor, limit=limit))


@router.get("/referral/level-b", response_model=SuccessEnvelope[LevelBListOut], responses=_ERRORS)
async def level_b(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[LevelBListOut]:
    """Display only: masked usernames and a count. No amounts and no commission (D-069)."""
    return success(await service.level_b(auth, cursor=cursor, limit=limit))


@router.get(
    "/referral/commission-history",
    response_model=SuccessEnvelope[CommissionListOut],
    responses=_ERRORS,
)
async def commission_history(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[CommissionListOut]:
    return success(await service.commission_history(auth, cursor=cursor, limit=limit))
