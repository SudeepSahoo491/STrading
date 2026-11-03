"""The promotional bonus the user claims (owner decision D-124).

* ``GET /v1/promotions/bonus``: whether the caller has a bonus, its amount and whether it is
  already claimed. The app shows the claim screen over Home while ``claimable`` is true.
* ``POST /v1/promotions/bonus/claim`` (``Idempotency-Key``): the claim. It writes the claim and
  the resale-capacity credit; a second claim returns the first unchanged.

The amount is a resale-capacity credit only (D-065, D-070). The campaign's size and remaining
count are never shown to users (the admin dashboard shows them).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from strading.api.routes.schemas import error_responses
from strading.auth.dependencies import READ_LIMIT, CurrentAuth, authenticated_principal
from strading.core.envelope import MoneyOut, StrictModel, SuccessEnvelope, money_out, success
from strading.core.errors import AppError, ErrorCode
from strading.db.engine import Database
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome, idempotency
from strading.promotions import first_1000

router = APIRouter(prefix="/v1", tags=["promotions"])

BonusState = Literal["USABLE", "LOCKED", "REVOKED"]


class BonusOut(StrictModel):
    bonus_id: str
    amount: MoneyOut
    state: BonusState
    claimed: bool
    claimed_at: datetime | None


class BonusStatusOut(StrictModel):
    # True while the caller has a bonus that is not claimed yet.
    claimable: bool
    bonus: BonusOut | None


class BonusClaimOut(StrictModel):
    bonus_id: str
    claim_id: str
    amount: MoneyOut
    state: BonusState
    claimed_at: datetime


def _db(request: Request) -> Database:
    db = getattr(request.app.state, "db", None)
    if db is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return db  # type: ignore[no-any-return]


Db = Annotated[Database, Depends(_db)]
ClaimGuard = Annotated[
    IdempotencyGuard,
    Depends(idempotency("promotions.bonus_claim", authenticated_principal)),
]


@router.get(
    "/promotions/bonus",
    response_model=SuccessEnvelope[BonusStatusOut],
    responses=error_responses(401, 503),
    dependencies=[READ_LIMIT],
)
async def bonus_status(auth: CurrentAuth, db: Db) -> SuccessEnvelope[BonusStatusOut]:
    async with db.transaction() as session:
        bonus = await first_1000.user_bonus(session, auth.user_id)
    if bonus is None:
        return success(BonusStatusOut(claimable=False, bonus=None))
    claimed = bonus.claimed_at is not None
    return success(
        BonusStatusOut(
            claimable=not claimed and bonus.state != "REVOKED",
            bonus=BonusOut(
                bonus_id=bonus.grant_public_id,
                amount=money_out(bonus.amount_paise),
                state=bonus.state,
                claimed=claimed,
                claimed_at=bonus.claimed_at,
            ),
        )
    )


@router.post(
    "/promotions/bonus/claim",
    status_code=201,
    response_model=SuccessEnvelope[BonusClaimOut],
    responses=error_responses(401, 404, 409, 422, 503),
)
async def claim_bonus(auth: CurrentAuth, guard: ClaimGuard) -> Any:
    """Claim the caller's bonus once: a resale-capacity credit, never cash."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        claimed = await first_1000.claim(session, auth)
        return IdempotentOutcome(
            201 if claimed.created else 200,
            BonusClaimOut(
                bonus_id=claimed.grant_public_id,
                claim_id=claimed.claim_public_id,
                amount=money_out(claimed.amount_paise),
                state=claimed.state,
                claimed_at=claimed.claimed_at,
            ),
        )

    return await guard.run(operation)
