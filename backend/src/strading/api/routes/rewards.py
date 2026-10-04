"""Reward display (PDF §30, §31; owner decisions C-014/D-072, D-070).

* ``GET /v1/rewards/summary``: "Total Reward Earned Today" and "Total Reward", each with its two
  components (purchase rewards and confirmed referral commission), labelled as rewards.
* ``GET /v1/rewards/history``: reward-ledger entries, plus the first-1000 promotional bonus as
  its own line.
* ``GET /v1/balance-history``: §31's separate categories, never one combined balance.
* ``GET /v1/balance-record``: the Balance Record (owner, D-084): Income and Expense tabs with
  category chips, each selling-capacity event with its exact time and the remaining selling
  capacity after it (recorded events only; never the private override).

Read-only. Rewards are never cash, never withdrawable and never a wallet (§22, D-065).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth
from strading.core.envelope import SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.rewards.balance_record import RecordCategory, RecordSide
from strading.rewards.service import BalanceFilter, RewardService
from strading.rewards.views import (
    BalanceHistoryOut,
    BalanceRecordOut,
    RewardHistoryOut,
    RewardSummaryOut,
)

router = APIRouter(prefix="/v1", tags=["rewards"])
_ERRORS = error_responses(401, 422, 503)


def reward_service(request: Request) -> RewardService:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return RewardService(db)


Rewards = Annotated[RewardService, Depends(reward_service)]
Cursor = Annotated[str | None, Query(max_length=200)]
Limit = Annotated[int, Query(ge=1, le=50)]


@router.get(
    "/rewards/summary",
    response_model=SuccessEnvelope[RewardSummaryOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def reward_summary(auth: CurrentAuth, service: Rewards) -> SuccessEnvelope[RewardSummaryOut]:
    return success(await service.summary(auth))


@router.get(
    "/rewards/history",
    response_model=SuccessEnvelope[RewardHistoryOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def reward_history(
    auth: CurrentAuth, service: Rewards, cursor: Cursor = None, limit: Limit = 20
) -> SuccessEnvelope[RewardHistoryOut]:
    return success(await service.history(auth, cursor=cursor, limit=limit))


@router.get(
    "/balance-history",
    response_model=SuccessEnvelope[BalanceHistoryOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def balance_history(
    auth: CurrentAuth,
    service: Rewards,
    filter: BalanceFilter = "ALL",  # noqa: A002 - the documented query parameter name (§31)
    cursor: Cursor = None,
    limit: Limit = 20,
) -> SuccessEnvelope[BalanceHistoryOut]:
    return success(await service.balance_history(auth, category=filter, cursor=cursor, limit=limit))


@router.get(
    "/balance-record",
    response_model=SuccessEnvelope[BalanceRecordOut],
    responses=_ERRORS,
    dependencies=[READ_LIMIT],
)
async def balance_record(
    auth: CurrentAuth,
    service: Rewards,
    side: RecordSide = "INCOME",
    category: RecordCategory = "ALL",
    cursor: Cursor = None,
    limit: Limit = 20,
) -> SuccessEnvelope[BalanceRecordOut]:
    return success(
        await service.balance_record(auth, side=side, category=category, cursor=cursor, limit=limit)
    )
