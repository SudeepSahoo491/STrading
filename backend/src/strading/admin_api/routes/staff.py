"""Staff management: the staff list, ADMIN invitations, approval, suspension, restoration and the
delegation record (D-012, D-083 item 1; engineering D-087). Every change is SUPER_ADMIN with
step-up and is audited. An approved ADMIN has zero permissions; delegation is refused until the
owner delegates a capability (``staff.permissions.DELEGABLE`` is empty)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select

from strading.admin_api.common import ERRORS, PublicId, Reason, ReasonIn
from strading.admin_api.deps import Db, require, staff_services
from strading.auth.staff import StaffPrincipal
from strading.core.envelope import StrictModel, SuccessEnvelope, success
from strading.db.models.staff import AdminUser, AdminUserEvent
from strading.staff import accounts, invitations
from strading.staff.permissions import capabilities_of, change_delegation
from strading.staff.records import staff_by_public_id

router = APIRouter(prefix="/v1/admin", tags=["admin-staff"])

Read = Annotated[StaffPrincipal, Depends(require("staff.read"))]
Manage = Annotated[StaffPrincipal, Depends(require("staff.manage", step_up=True))]


class StaffItem(StrictModel):
    staff_id: str
    username: str
    role: str
    status: str
    phone_last4: str
    primary_email: str
    has_secondary_email: bool
    created_at: datetime
    approved_at: datetime | None


class StaffList(StrictModel):
    items: list[StaffItem]


class StaffEvent(StrictModel):
    event_type: str
    actor_id: str
    reason: str
    created_at: datetime


class StaffDetail(StaffItem):
    capabilities: list[str]
    events: list[StaffEvent]


class StatusOut(StrictModel):
    staff_id: str
    status: str
    capabilities: list[str]


class DelegationIn(StrictModel):
    capability: Annotated[str, Field(min_length=3, max_length=64)]
    action: Literal["GRANT", "REVOKE"]
    reason: Reason


class InvitationIn(StrictModel):
    email: Annotated[str, Field(min_length=6, max_length=254)]
    phone: Annotated[str, Field(min_length=8, max_length=32)]
    expires_in_hours: Annotated[int, Field(ge=1, le=168)]
    reason: Reason


class InvitationCreated(StrictModel):
    invitation_id: str
    invitation_token: str
    expires_at: datetime


class InvitationItem(StrictModel):
    invitation_id: str
    role: str
    email: str
    phone_last4: str
    created_by: str
    created_at: datetime
    expires_at: datetime
    status: str


class InvitationList(StrictModel):
    items: list[InvitationItem]


def _item(user: AdminUser) -> StaffItem:
    return StaffItem(
        staff_id=user.public_id,
        username=user.username,
        role=user.role,
        status=user.status,
        phone_last4=user.phone_last4,
        primary_email=user.primary_email,
        has_secondary_email=user.secondary_email is not None,
        created_at=user.created_at,
        approved_at=user.approved_at,
    )


@router.get("/admins", response_model=SuccessEnvelope[StaffList], responses=ERRORS)
async def list_admins(principal: Read, db: Db) -> SuccessEnvelope[StaffList]:
    async with db.transaction() as session:
        users = await accounts.list_staff(session, principal)
    return success(StaffList(items=[_item(user) for user in users]))


@router.get("/admins/{staff_id}", response_model=SuccessEnvelope[StaffDetail], responses=ERRORS)
async def get_admin(staff_id: PublicId, principal: Read, db: Db) -> SuccessEnvelope[StaffDetail]:
    async with db.transaction() as session:
        user = await staff_by_public_id(session, staff_id)
        capabilities = await capabilities_of(session, role=user.role, admin_user_id=user.id)
        events = (
            await session.execute(
                select(AdminUserEvent)
                .where(AdminUserEvent.admin_user_id == user.id)
                .order_by(AdminUserEvent.created_at.desc())
                .limit(100)
            )
        ).scalars()
        detail = StaffDetail(
            **_item(user).model_dump(),
            capabilities=sorted(capabilities),
            events=[
                StaffEvent(
                    event_type=e.event_type,
                    actor_id=e.actor_id,
                    reason=e.reason,
                    created_at=e.created_at,
                )
                for e in events
            ],
        )
    return success(detail)


async def _transition(
    request: Request,
    db: Db,
    principal: StaffPrincipal,
    staff_id: str,
    action: accounts.Transition,
    reason: str,
) -> StatusOut:
    async with db.transaction() as session:
        status = await accounts.change_staff_status(
            session,
            staff_services(request),
            principal,
            staff_public_id=staff_id,
            action=action,
            reason=reason,
        )
        user = await staff_by_public_id(session, staff_id)
        capabilities = await capabilities_of(session, role=user.role, admin_user_id=user.id)
    return StatusOut(staff_id=user.public_id, status=status, capabilities=sorted(capabilities))


@router.post(
    "/admins/{staff_id}/approve", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def approve_admin(
    staff_id: PublicId, body: ReasonIn, request: Request, principal: Manage, db: Db
) -> SuccessEnvelope[StatusOut]:
    """Approve after checking the staff ID the invitee reports (D-012 item 3). Zero
    permissions follow (D-083 item 1)."""
    return success(await _transition(request, db, principal, staff_id, "APPROVE", body.reason))


@router.post(
    "/admins/{staff_id}/suspend", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def suspend_admin(
    staff_id: PublicId, body: ReasonIn, request: Request, principal: Manage, db: Db
) -> SuccessEnvelope[StatusOut]:
    return success(await _transition(request, db, principal, staff_id, "SUSPEND", body.reason))


@router.post(
    "/admins/{staff_id}/restore", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def restore_admin(
    staff_id: PublicId, body: ReasonIn, request: Request, principal: Manage, db: Db
) -> SuccessEnvelope[StatusOut]:
    return success(await _transition(request, db, principal, staff_id, "RESTORE", body.reason))


@router.post(
    "/admins/{staff_id}/capabilities", response_model=SuccessEnvelope[StatusOut], responses=ERRORS
)
async def change_capability(
    staff_id: PublicId, body: DelegationIn, principal: Manage, db: Db
) -> SuccessEnvelope[StatusOut]:
    """The delegation record (D-083 item 1). Refused for every capability until the owner
    delegates one to ADMIN."""
    async with db.transaction() as session:
        await change_delegation(
            session,
            principal,
            staff_public_id=staff_id,
            capability=body.capability,
            action=body.action,
            reason=body.reason,
        )
        user = await staff_by_public_id(session, staff_id)
        capabilities = await capabilities_of(session, role=user.role, admin_user_id=user.id)
    return success(
        StatusOut(staff_id=user.public_id, status=user.status, capabilities=sorted(capabilities))
    )


@router.post(
    "/invitations",
    status_code=201,
    response_model=SuccessEnvelope[InvitationCreated],
    responses=ERRORS,
)
async def create_invitation(
    body: InvitationIn, request: Request, principal: Manage, db: Db
) -> SuccessEnvelope[InvitationCreated]:
    """The one-time invitation token is returned once, to pass to the invitee outside STrading."""
    async with db.transaction() as session:
        issued = await invitations.create_invitation(
            session,
            staff_services(request),
            principal,
            email=body.email,
            phone=body.phone,
            expires_in_hours=body.expires_in_hours,
            reason=body.reason,
        )
    return success(
        InvitationCreated(
            invitation_id=issued.public_id,
            invitation_token=issued.token,
            expires_at=issued.expires_at,
        )
    )


@router.get("/invitations", response_model=SuccessEnvelope[InvitationList], responses=ERRORS)
async def list_invitations(
    request: Request, principal: Read, db: Db
) -> SuccessEnvelope[InvitationList]:
    now = staff_services(request).clock()
    async with db.transaction() as session:
        rows = await invitations.list_invitations(session, principal)

    def status(row: object) -> str:
        if row.accepted_at is not None:  # type: ignore[attr-defined]
            return "ACCEPTED"
        if row.revoked_at is not None:  # type: ignore[attr-defined]
            return "REVOKED"
        return "EXPIRED" if row.expires_at <= now else "OPEN"  # type: ignore[attr-defined]

    return success(
        InvitationList(
            items=[
                InvitationItem(
                    invitation_id=row.public_id,
                    role=row.role,
                    email=row.email,
                    phone_last4=row.phone_last4,
                    created_by=row.created_by,
                    created_at=row.created_at,
                    expires_at=row.expires_at,
                    status=status(row),
                )
                for row in rows
            ]
        )
    )


@router.post(
    "/invitations/{invitation_id}/revoke",
    response_model=SuccessEnvelope[InvitationList],
    responses=ERRORS,
)
async def revoke_invitation(
    invitation_id: PublicId, body: ReasonIn, request: Request, principal: Manage, db: Db
) -> SuccessEnvelope[InvitationList]:
    async with db.transaction() as session:
        await invitations.revoke_invitation(
            session,
            staff_services(request),
            principal,
            invitation_public_id=invitation_id,
            reason=body.reason,
        )
    return await list_invitations(request, principal, db)
