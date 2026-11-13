"""The TEAM tab and referral read APIs (PDF §19, §29; owner decision D-069).

All endpoints need a bearer token and answer only about the caller as referrer. There is no
endpoint that records, edits or reassigns a referral: attribution happens only at sign-up
(``/v1/auth/referral-preview`` and ``/v1/auth/register``), and commissions are created and
credited only by the backend, in the §56 finalization transaction (owner, D-080 item 5).

My Tab's referral milestone boxes (owner, D-080 item 8): ``GET /v1/referral/milestones`` and
``POST /v1/referral/milestones/{code}/claim`` (``Idempotency-Key``; each box once; the
server counts and credits resale capacity only).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth, authenticated_principal
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.referrals import milestones
from strading.referrals.milestones import MilestoneClaimOut, MilestonesOut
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
MilestoneCode = Annotated[str, Path(min_length=1, max_length=4, pattern="^[A-Za-z]{1,4}$")]
ClaimGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("referrals.milestone_claim", authenticated_principal, scope_to_path=True)),
]


@router.get(
    "/referral/code",
    response_model=SuccessEnvelope[ReferralCodeOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def referral_code(auth: CurrentAuth, service: Referrals) -> SuccessEnvelope[ReferralCodeOut]:
    """The caller's code and the App Link that carries it (§29 "Share referral link")."""
    return success(await service.code(auth))


@router.get(
    "/referral/dashboard",
    response_model=SuccessEnvelope[ReferralDashboardOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def referral_dashboard(
    auth: CurrentAuth, service: Referrals
) -> SuccessEnvelope[ReferralDashboardOut]:
    return success(await service.dashboard(auth))


@router.get(
    "/team", response_model=SuccessEnvelope[TeamOut], responses=_ERRORS, dependencies=[READ_LIMIT]
)
async def team(auth: CurrentAuth, service: Referrals) -> SuccessEnvelope[TeamOut]:
    """The TEAM tab (§29): the code, the share link and the dashboard cards."""
    return success(await service.team(auth))


@router.get(
    "/referral/level-a",
    response_model=SuccessEnvelope[LevelAListOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def level_a(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[LevelAListOut]:
    """Direct referrals: username, eligible purchases and the caller's own commission."""
    return success(await service.level_a(auth, cursor=cursor, limit=limit))


@router.get(
    "/referral/level-b",
    response_model=SuccessEnvelope[LevelBListOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def level_b(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[LevelBListOut]:
    """Display only: masked usernames and a count. No amounts and no commission (D-069)."""
    return success(await service.level_b(auth, cursor=cursor, limit=limit))


@router.get(
    "/referral/commission-history",
    response_model=SuccessEnvelope[CommissionListOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def commission_history(
    auth: CurrentAuth, service: Referrals, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[CommissionListOut]:
    return success(await service.commission_history(auth, cursor=cursor, limit=limit))


@router.get(
    "/referral/milestones",
    response_model=SuccessEnvelope[MilestonesOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def referral_milestones(
    auth: CurrentAuth, service: Referrals
) -> SuccessEnvelope[MilestonesOut]:
    """My Tab's three milestone boxes and the caller's completed direct referrals (D-080)."""
    return success(await service.milestones(auth))


@router.post(
    "/referral/milestones/{code}/claim",
    status_code=201,
    response_model=SuccessEnvelope[MilestoneClaimOut],
    responses=error_responses(401, 403, 404, 409, 422, 503),
)
async def claim_referral_milestone(
    code: MilestoneCode, auth: CurrentAuth, guard: ClaimGuard
) -> Any:
    """Claim one box once its threshold is reached: a resale-capacity credit, never cash."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        return IdempotentOutcome(201, await milestones.claim(session, auth, code))

    return await guard.run(operation)
