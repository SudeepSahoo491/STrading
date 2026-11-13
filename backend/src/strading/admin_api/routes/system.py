"""The dashboard, system health, the audit viewer, configuration and feature flags, licences and
Owned Things (PDF §35, §39, §59, §67; owner D-032 as reconciled by D-083 item 6 and D-085;
D-070; engineering D-087).

* **Audit** (step-up): the append-only, hash-chained audit log, filterable, and its chain
  verification. Nothing here can change or delete an entry. The private-override security
  records have their own chain in the Private Balance Overrides section.
* **Configuration** (SUPER_ADMIN, step-up): only the known keys with typed validators
  (``runtime_config``); the pooled-capacity legal gate stays enforced there (§12). The global
  reward rate has its own endpoint (``/reward-policy``); the referral commission and the platform
  fee are not editable (D-080 item 5, D-057).
* **System health**: readiness of the database and Redis, the outbox backlog, the Message Box
  projection watermark and the audit chain head. No secrets or connection details.
* **Maintenance mode** (SUPER_ADMIN, step-up, D-119 item 5): the ``platform.maintenance`` remote
  config with its history. It affects the consumer API only, never this one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strading.admin_api.common import (
    ERRORS,
    Cursor,
    Limit,
    PublicId,
    Reason,
    UserFilter,
    guard,
    optional_user_id,
    page,
    public_id,
)
from strading.admin_api.deps import Db, require, staff_services
from strading.audit.verify import verify_audit_chain
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.core.errors import AppError, ErrorCode
from strading.core.health import _run_check
from strading.db.models.audit import AuditLog
from strading.db.models.behaviour import AdminInterventionCase
from strading.db.models.conduct import REVIEW_OPEN, ReferralAccountabilityCase, RiskReviewCase
from strading.db.models.evidence import OPEN_REVIEW_STATUSES, OwnedItem, PaymentReviewCase
from strading.db.models.identity import User
from strading.db.models.licences import License, LicenseStatusEvent
from strading.db.models.notifications import ProjectionWatermark
from strading.db.models.ops import OutboxEvent
from strading.db.models.products import Product
from strading.db.models.promotions import PromotionCampaign
from strading.db.models.refunds import REFUND_OPEN, RefundCase
from strading.db.models.runtime_config import FeatureFlag, PolicyVersion, RemoteConfig
from strading.db.models.staff import AdminUser
from strading.db.models.support import TICKET_OPEN, SupportTicket
from strading.ops.idempotency import IdempotencyGuard, IdempotentOutcome
from strading.runtime_config import RuntimeConfigError, set_flag, set_remote_config
from strading.runtime_config.service import KNOWN_FLAGS, KNOWN_REMOTE_CONFIGS, MAINTENANCE_KEY

router = APIRouter(prefix="/v1/admin", tags=["admin-system"])

Dashboard = Annotated[StaffPrincipal, Depends(require("dashboard.read"))]
SystemRead = Annotated[StaffPrincipal, Depends(require("system.read"))]
AuditRead = Annotated[StaffPrincipal, Depends(require("audit.read", step_up=True))]
ConfigRead = Annotated[StaffPrincipal, Depends(require("config.read"))]
ConfigManage = Annotated[StaffPrincipal, Depends(require("config.manage", step_up=True))]
FlagsManage = Annotated[StaffPrincipal, Depends(require("feature_flags.manage", step_up=True))]
ReadLicences = Annotated[StaffPrincipal, Depends(require("licences.read"))]
ReadOwned = Annotated[StaffPrincipal, Depends(require("owned_items.read"))]
ConfigGuard = Annotated[IdempotencyGuard, Depends(guard("config.set"))]
FlagGuard = Annotated[IdempotencyGuard, Depends(guard("feature_flags.set"))]
MaintenanceGuard = Annotated[IdempotencyGuard, Depends(guard("maintenance.set"))]


class DashboardOut(StrictModel):
    payment_reviews_open: int
    refunds_open: int
    tickets_open: int
    risk_reviews_open: int
    interventions_open: int
    referral_accountability_open: int
    products_awaiting_moderation: int
    restricted_accounts: int
    staff_awaiting_approval: int
    first_1000_remaining: int | None
    first_1000_status: str | None
    # The campaign's real size (10,000 since D-124); shown to staff only, never to users.
    first_1000_total: int | None = None


class CheckOut(StrictModel):
    name: str
    ok: bool


class SystemHealthOut(StrictModel):
    ready: bool
    checks: list[CheckOut]
    outbox_pending: int
    outbox_oldest_pending_at: datetime | None
    outbox_failing: int
    projection_watermarks: dict[str, datetime]
    audit_chain_head: int | None
    checked_at: datetime


class AuditOut(StrictModel):
    chain_position: int
    actor_type: str
    actor_id: str | None
    action: str
    resource_type: str
    resource_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str | None
    request_id: str | None
    created_at: datetime
    row_hash: str


class AuditList(StrictModel):
    items: list[AuditOut]
    next_cursor: str | None


class ChainOut(StrictModel):
    ok: bool
    rows_checked: int
    first_bad_position: int | None
    problem: str | None


class FlagOut(StrictModel):
    key: str
    value: bool
    version: int | None


class ConfigOut(StrictModel):
    key: str
    config_class: str
    value: Any
    version: int | None


class PolicyOut(StrictModel):
    policy_key: str
    version: int
    effective_from: datetime


class ConfigState(StrictModel):
    feature_flags: list[FlagOut]
    remote_config: list[ConfigOut]
    policies: list[PolicyOut]
    editable_policies: list[str]
    fixed_policies: list[str]


class ConfigIn(StrictModel):
    key: Annotated[str, Field(min_length=3, max_length=128)]
    value: Any
    reason: Reason
    effective_from: datetime | None = None


class FlagIn(StrictModel):
    key: Annotated[str, Field(min_length=3, max_length=64)]
    value: bool
    reason: Reason
    legal_approval_ref: Annotated[str | None, Field(max_length=128)] = None


class VersionOut(StrictModel):
    key: str
    version: int


class LicenceOut(StrictModel):
    licence_id: str
    grantee_id: str
    product_id: str
    licence_type_code: str
    status: str
    resale_allowed: bool
    issued_at: datetime


class LicenceList(StrictModel):
    items: list[LicenceOut]
    next_cursor: str | None


class LicenceEventOut(StrictModel):
    from_status: str | None
    to_status: str
    reason: str
    actor: str
    created_at: datetime


class LicenceDetail(LicenceOut):
    licence_hash: str | None
    licence_version: int
    platform_terms_version: str | None
    product_file_hash: str | None
    events: list[LicenceEventOut]


class OwnedOut(StrictModel):
    user_id: str
    product_id: str
    licence_id: str | None
    access_status: str
    last_authorization_check_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None


class OwnedList(StrictModel):
    items: list[OwnedOut]
    next_cursor: str | None


async def _count(session: AsyncSession, statement: Any) -> int:
    return int((await session.execute(statement)).scalar_one())


# ---- dashboard and health ---------------------------------------------------------------------
@router.get("/dashboard", response_model=SuccessEnvelope[DashboardOut], responses=ERRORS)
async def dashboard(principal: Dashboard, db: Db) -> SuccessEnvelope[DashboardOut]:
    """The queues at a glance, and the first-1000 counter (D-070: shown on the dashboard)."""
    async with db.transaction() as session:
        campaign = (
            await session.execute(
                select(PromotionCampaign).where(PromotionCampaign.code == "FIRST_1000")
            )
        ).scalar_one_or_none()
        out = DashboardOut(
            payment_reviews_open=await _count(
                session,
                select(func.count()).where(PaymentReviewCase.status.in_(OPEN_REVIEW_STATUSES)),
            ),
            refunds_open=await _count(
                session, select(func.count()).where(RefundCase.status.in_(REFUND_OPEN))
            ),
            tickets_open=await _count(
                session, select(func.count()).where(SupportTicket.status.in_(TICKET_OPEN))
            ),
            risk_reviews_open=await _count(
                session, select(func.count()).where(RiskReviewCase.status.in_(REVIEW_OPEN))
            ),
            interventions_open=await _count(
                session, select(func.count()).where(AdminInterventionCase.status == "OPEN")
            ),
            referral_accountability_open=await _count(
                session, select(func.count()).where(ReferralAccountabilityCase.status == "OPEN")
            ),
            products_awaiting_moderation=await _count(
                session, select(func.count()).where(Product.moderation_status == "PENDING")
            ),
            restricted_accounts=await _count(
                session, select(func.count()).where(User.status != "ACTIVE")
            ),
            staff_awaiting_approval=await _count(
                session, select(func.count()).where(AdminUser.status == "PENDING_APPROVAL")
            ),
            first_1000_remaining=None if campaign is None else campaign.remaining_slots,
            first_1000_status=None if campaign is None else campaign.status,
            first_1000_total=None if campaign is None else campaign.total_slots,
        )
    return success(out)


@router.get("/system-health", response_model=SuccessEnvelope[SystemHealthOut], responses=ERRORS)
async def system_health(
    request: Request, principal: SystemRead, db: Db
) -> SuccessEnvelope[SystemHealthOut]:
    settings = request.app.state.settings
    checks = []
    for check in getattr(request.app.state, "readiness_checks", []):
        checks.append(
            CheckOut(
                name=check.name, ok=await _run_check(check, settings.readiness_timeout_seconds)
            )
        )
    async with db.transaction() as session:
        pending = await _count(
            session, select(func.count()).where(OutboxEvent.dispatched_at.is_(None))
        )
        oldest = (
            await session.execute(
                select(func.min(OutboxEvent.created_at)).where(OutboxEvent.dispatched_at.is_(None))
            )
        ).scalar_one()
        failing = await _count(
            session,
            select(func.count()).where(
                OutboxEvent.dispatched_at.is_(None), OutboxEvent.attempts > 0
            ),
        )
        watermarks = {
            row.consumer: row.starts_at
            for row in (await session.execute(select(ProjectionWatermark))).scalars()
        }
        head = (await session.execute(select(func.max(AuditLog.chain_position)))).scalar_one()
    return success(
        SystemHealthOut(
            ready=all(check.ok for check in checks),
            checks=checks,
            outbox_pending=pending,
            outbox_oldest_pending_at=oldest,
            outbox_failing=failing,
            projection_watermarks=watermarks,
            audit_chain_head=head,
            checked_at=staff_services(request).clock(),
        )
    )


# ---- audit (§67) ------------------------------------------------------------------------------
@router.get("/audit", response_model=SuccessEnvelope[AuditList], responses=ERRORS)
async def audit_log(
    principal: AuditRead,
    db: Db,
    action: Annotated[str | None, Query(max_length=64)] = None,
    resource_type: Annotated[str | None, Query(max_length=64)] = None,
    resource_id: Annotated[str | None, Query(max_length=128)] = None,
    actor_id: Annotated[str | None, Query(max_length=64)] = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[AuditList]:
    """The append-only, hash-chained audit log, newest first (read only)."""
    statement = select(AuditLog)
    for column, value in (
        (AuditLog.action, action),
        (AuditLog.resource_type, resource_type),
        (AuditLog.resource_id, resource_id),
        (AuditLog.actor_id, actor_id),
    ):
        if value is not None:
            statement = statement.where(column == value)
    async with db.transaction() as session:
        rows, next_cursor = await page(
            session,
            statement,
            created=AuditLog.created_at,
            key=AuditLog.chain_position,
            sort="admin_audit",
            cursor=cursor,
            limit=limit,
        )
    return success(
        AuditList(
            items=[
                AuditOut(
                    chain_position=row.AuditLog.chain_position,
                    actor_type=row.AuditLog.actor_type,
                    actor_id=row.AuditLog.actor_id,
                    action=row.AuditLog.action,
                    resource_type=row.AuditLog.resource_type,
                    resource_id=row.AuditLog.resource_id,
                    before=row.AuditLog.before_snapshot,
                    after=row.AuditLog.after_snapshot,
                    reason=row.AuditLog.reason,
                    request_id=row.AuditLog.request_id,
                    created_at=row.AuditLog.created_at,
                    row_hash=row.AuditLog.row_hash,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )


@router.get("/audit/verify", response_model=SuccessEnvelope[ChainOut], responses=ERRORS)
async def verify_audit(principal: AuditRead, db: Db) -> SuccessEnvelope[ChainOut]:
    async with db.transaction() as session:
        result = await verify_audit_chain(session)
    return success(
        ChainOut(
            ok=result.ok,
            rows_checked=result.rows_checked,
            first_bad_position=result.first_bad_position,
            problem=result.problem,
        )
    )


# ---- configuration (§39, D-083 item 6) ----------------------------------------------------------
@router.get("/config", response_model=SuccessEnvelope[ConfigState], responses=ERRORS)
async def config_state(principal: ConfigRead, db: Db) -> SuccessEnvelope[ConfigState]:
    async with db.transaction() as session:
        flags = []
        for key in sorted(KNOWN_FLAGS):
            row = (
                await session.execute(
                    select(FeatureFlag)
                    .where(FeatureFlag.key == key)
                    .order_by(FeatureFlag.version.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            flags.append(
                FlagOut(
                    key=key,
                    value=False if row is None else row.value,
                    version=None if row is None else row.version,
                )
            )
        configs = []
        for key, (config_class, _) in sorted(KNOWN_REMOTE_CONFIGS.items()):
            current = (
                await session.execute(
                    select(RemoteConfig)
                    .where(RemoteConfig.key == key)
                    .order_by(RemoteConfig.version.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            configs.append(
                ConfigOut(
                    key=key,
                    config_class=config_class,
                    value=None if current is None else current.value,
                    version=None if current is None else current.version,
                )
            )
        latest = (
            select(PolicyVersion.policy_key, func.max(PolicyVersion.version).label("version"))
            .group_by(PolicyVersion.policy_key)
            .subquery()
        )
        policies = (
            await session.execute(
                select(PolicyVersion)
                .join(
                    latest,
                    (latest.c.policy_key == PolicyVersion.policy_key)
                    & (latest.c.version == PolicyVersion.version),
                )
                .order_by(PolicyVersion.policy_key)
            )
        ).scalars()
        policy_out = [
            PolicyOut(policy_key=p.policy_key, version=p.version, effective_from=p.effective_from)
            for p in policies
        ]
    return success(
        ConfigState(
            feature_flags=flags,
            remote_config=configs,
            policies=policy_out,
            editable_policies=["rewards.config (POST /v1/admin/reward-policy)"],
            fixed_policies=["referrals.commission", "marketplace.fee"],
        )
    )


@router.post("/config", response_model=SuccessEnvelope[VersionOut], responses=ERRORS)
async def set_config(
    body: ConfigIn, request: Request, principal: ConfigManage, idem: ConfigGuard
) -> JSONResponse:
    """A typed remote-config change (known keys only; never executable, §39)."""
    if body.key not in KNOWN_REMOTE_CONFIGS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "This configuration key cannot be changed here.")
    now = staff_services(request).clock()
    if body.effective_from is not None and body.effective_from < now:
        raise AppError(ErrorCode.VALIDATION_ERROR, "The effective time is now or later.")

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        try:
            version = await set_remote_config(
                session,
                key=body.key,
                value=body.value,
                actor=principal.actor,
                reason=body.reason,
                effective_from=body.effective_from,
            )
        except RuntimeConfigError as exc:
            raise AppError(ErrorCode.CONFLICT_STATE, str(exc)) from None
        return IdempotentOutcome(200, VersionOut(key=body.key, version=version))

    return await idem.run(operation)


@router.post("/feature-flags", response_model=SuccessEnvelope[VersionOut], responses=ERRORS)
async def set_feature_flag(
    body: FlagIn, request: Request, principal: FlagsManage, idem: FlagGuard
) -> JSONResponse:
    """A feature flag (SUPER_ADMIN, step-up). Enabling pooled capacity in production also needs
    a legal-approval reference (D-032, D-083 item 6)."""
    if body.key not in KNOWN_FLAGS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown feature flag.")
    environment = request.app.state.settings.env

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        try:
            version = await set_flag(
                session,
                key=body.key,
                value=body.value,
                actor=principal.actor,
                reason=body.reason,
                environment=environment,
                legal_approval_ref=body.legal_approval_ref,
            )
        except RuntimeConfigError as exc:
            raise AppError(ErrorCode.CONFLICT_STATE, str(exc)) from None
        return IdempotentOutcome(200, VersionOut(key=body.key, version=version))

    return await idem.run(operation)


# ---- maintenance mode (D-119 item 5) ----------------------------------------------------------
class MaintenanceChangeOut(StrictModel):
    version: int
    active: bool
    message: str
    changed_by: str
    reason: str
    changed_at: datetime


class MaintenanceStateOut(StrictModel):
    active: bool
    message: str
    version: int | None
    changed_by: str | None
    changed_at: datetime | None
    history: list[MaintenanceChangeOut]


class MaintenanceIn(StrictModel):
    active: bool
    message: Annotated[str, Field(max_length=300)] = ""
    reason: Reason


def _maintenance_change(row: RemoteConfig) -> MaintenanceChangeOut:
    value = row.value if isinstance(row.value, dict) else {}
    return MaintenanceChangeOut(
        version=row.version,
        active=bool(value.get("active")),
        message=str(value.get("message") or ""),
        changed_by=row.changed_by,
        reason=row.reason,
        changed_at=row.created_at,
    )


async def _maintenance_state(session: AsyncSession) -> MaintenanceStateOut:
    rows = list(
        (
            await session.execute(
                select(RemoteConfig)
                .where(RemoteConfig.key == MAINTENANCE_KEY)
                .order_by(RemoteConfig.version.desc())
                .limit(50)
            )
        ).scalars()
    )
    history = [_maintenance_change(row) for row in rows]
    current = history[0] if history else None
    return MaintenanceStateOut(
        active=False if current is None else current.active,
        message="" if current is None else current.message,
        version=None if current is None else current.version,
        changed_by=None if current is None else current.changed_by,
        changed_at=None if current is None else current.changed_at,
        history=history,
    )


@router.get("/maintenance", response_model=SuccessEnvelope[MaintenanceStateOut], responses=ERRORS)
async def maintenance_state(principal: ConfigRead, db: Db) -> SuccessEnvelope[MaintenanceStateOut]:
    """The current maintenance state and who changed it, newest first."""
    async with db.transaction() as session:
        return success(await _maintenance_state(session))


@router.post("/maintenance", response_model=SuccessEnvelope[MaintenanceStateOut], responses=ERRORS)
async def set_maintenance(
    body: MaintenanceIn, principal: ConfigManage, idem: MaintenanceGuard
) -> JSONResponse:
    """Switch maintenance on or off (SUPER_ADMIN, step-up, reason). Only the consumer API is
    affected, so this endpoint always stays reachable."""

    async def operation(session: AsyncSession) -> IdempotentOutcome:
        try:
            await set_remote_config(
                session,
                key=MAINTENANCE_KEY,
                value={"active": body.active, "message": body.message.strip()},
                actor=principal.actor,
                reason=body.reason,
            )
        except RuntimeConfigError as exc:
            raise AppError(ErrorCode.VALIDATION_ERROR, str(exc)) from None
        return IdempotentOutcome(200, await _maintenance_state(session))

    return await idem.run(operation)


# ---- licences and Owned Things ------------------------------------------------------------------
def _licence(row: Any) -> LicenceOut:
    licence: License = row.License
    return LicenceOut(
        licence_id=licence.public_id,
        grantee_id=row.grantee,
        product_id=row.product,
        licence_type_code=licence.licence_type_code,
        status=licence.status,
        resale_allowed=licence.resale_allowed,
        issued_at=licence.issued_at,
    )


def _licence_query() -> Any:
    return (
        select(License, User.public_id.label("grantee"), Product.public_id.label("product"))
        .join(User, User.id == License.grantee_user_id)
        .join(Product, Product.id == License.product_id)
    )


@router.get("/licenses", response_model=SuccessEnvelope[LicenceList], responses=ERRORS)
async def list_licences(
    principal: ReadLicences,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[LicenceList]:
    statement = _licence_query()
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(License.grantee_user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=License.issued_at,
            key=License.public_id,
            sort="admin_licences",
            cursor=cursor,
            limit=limit,
        )
    return success(LicenceList(items=[_licence(row) for row in rows], next_cursor=next_cursor))


@router.get(
    "/licenses/{licence_id}", response_model=SuccessEnvelope[LicenceDetail], responses=ERRORS
)
async def get_licence(
    licence_id: PublicId, principal: ReadLicences, db: Db
) -> SuccessEnvelope[LicenceDetail]:
    async with db.transaction() as session:
        row = (
            await session.execute(
                _licence_query().where(License.public_id == public_id(licence_id, "LIC"))
            )
        ).one_or_none()
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        events = (
            await session.execute(
                select(LicenseStatusEvent)
                .where(LicenseStatusEvent.license_id == row.License.id)
                .order_by(LicenseStatusEvent.created_at)
            )
        ).scalars()
        detail = LicenceDetail(
            **_licence(row).model_dump(),
            licence_hash=row.License.licence_hash,
            licence_version=row.License.licence_version,
            platform_terms_version=row.License.platform_terms_version,
            product_file_hash=row.License.product_file_hash,
            events=[
                LicenceEventOut(
                    from_status=e.from_status,
                    to_status=e.to_status,
                    reason=e.reason,
                    actor=e.actor,
                    created_at=e.created_at,
                )
                for e in events
            ],
        )
    return success(detail)


@router.get("/owned-items", response_model=SuccessEnvelope[OwnedList], responses=ERRORS)
async def list_owned_items(
    principal: ReadOwned,
    db: Db,
    user_id: UserFilter = None,
    cursor: Cursor = None,
    limit: Limit = 50,
) -> SuccessEnvelope[OwnedList]:
    """Owned Things and their access state (content is never served here, D-071)."""
    statement = (
        select(
            OwnedItem,
            User.public_id.label("owner"),
            Product.public_id.label("product"),
            License.public_id.label("licence"),
        )
        .join(User, User.id == OwnedItem.user_id)
        .join(Product, Product.id == OwnedItem.product_id)
        .outerjoin(License, License.id == OwnedItem.license_id)
    )
    async with db.transaction() as session:
        uid = await optional_user_id(session, user_id)
        if uid is not None:
            statement = statement.where(OwnedItem.user_id == uid)
        rows, next_cursor = await page(
            session,
            statement,
            created=OwnedItem.created_at,
            key=OwnedItem.id,
            sort="admin_owned",
            cursor=cursor,
            limit=limit,
        )
    return success(
        OwnedList(
            items=[
                OwnedOut(
                    user_id=row.owner,
                    product_id=row.product,
                    licence_id=row.licence,
                    access_status=row.OwnedItem.access_status,
                    last_authorization_check_at=row.OwnedItem.last_authorization_check_at,
                    created_at=row.OwnedItem.created_at,
                    revoked_at=row.OwnedItem.revoked_at,
                )
                for row in rows
            ],
            next_cursor=next_cursor,
        )
    )
