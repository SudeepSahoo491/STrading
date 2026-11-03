"""P10 authorization on real PostgreSQL: ADMIN recruitment with zero permissions, the per-route
matrix (SUPER_ADMIN reaches every gated route, an approved ADMIN reaches none, anonymous callers
none), IDOR-safe lookups and no second approval (owner D-012 approved by D-083 item 1, D-080
items 1 and 2; SECURITY_MODEL §4, §15)."""

from __future__ import annotations

import re
import uuid
from typing import Any

import pytest
from fastapi.routing import APIRoute

from strading.admin_api import deps
from strading.admin_api.routes import ROUTERS
from tests.integration.admin_helpers import (
    ADMIN_GMAIL,
    ADMIN_PHONE,
    AdminClient,
    accept_invitation,
    code_for,
    recruit_admin,
    super_admin,
)
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute
from tests.integration.listing_helpers import seed_licence, seed_product
from tests.integration.order_helpers import seed_user

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

_PREFIXES = {
    "user_id": "USR",
    "order_id": "ORD",
    "case_id": "CASE",
    "refund_id": "RFD",
    "staff_id": "STF",
    "invitation_id": "INV",
    "recovery_id": "ARC",
    "adjustment_id": "ADJ",
    "override_id": "OVR",
    "product_id": "PRD",
    "review_id": "REV",
    "ticket_id": "TKT",
    "message_id": "MSG",
    "alert_id": "ALR",
    "evidence_id": "EVS",
    "licence_id": "LIC",
    "incident_id": "FUI",
    "entry_id": "PEN",
}


def _calls(dependant: Any) -> list[Any]:
    found: list[Any] = []
    for sub in dependant.dependencies:
        found.append(sub.call)
        found.extend(_calls(sub))
    return found


def _gated_routes() -> list[tuple[str, str]]:
    routes = []
    for router in ROUTERS:
        for route in router.routes:
            assert isinstance(route, APIRoute)
            if any(hasattr(call, deps.CAPABILITY_MARK) for call in _calls(route.dependant)):
                for method in sorted(route.methods or ()):
                    routes.append((method, _fill(route.path)))
    return routes


def _fill(path: str) -> str:
    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "action":
            return "hide"
        return f"{_PREFIXES.get(name, 'USR')}-AAAAAAAAAAAA"

    return re.sub(r"\{(\w+)\}", value, path)


async def _call(client: AdminClient, method: str, path: str) -> Any:
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    if method == "GET":
        return await client.get(path, headers=headers)
    return await getattr(client.http, method.lower())(
        path, json={}, headers=client._headers(headers)
    )


# ---- recruitment (D-012, D-083 item 1) ----------------------------------------------------------
async def test_admin_recruitment_lifecycle_with_zero_permissions(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, boss, creds), env.client() as invitee:
        invitation = await boss.ok(
            "post",
            "/v1/admin/invitations",
            {
                "email": ADMIN_GMAIL[0],
                "phone": ADMIN_PHONE,
                "expires_in_hours": 24,
                "reason": "Recruit an operator",
            },
            status=201,
        )
        # The invitee proves the invited phone and Gmail; someone else's are refused.
        start = await invitee.ok(
            "post",
            "/v1/admin/invitations/accept",
            {"invitation_token": invitation["invitation_token"]},
            status=201,
        )
        assert (await invitee.phone(start["flow_token"], "+919812355555")).status_code == 401
        new = await accept_invitation(env, invitee, invitation["invitation_token"])
        # A pending ADMIN cannot sign in.
        pending = await invitee.post(
            "/v1/admin/auth/login", {"username": new.username, "password": new.password}
        )
        assert pending.status_code == 401
        # The invitation is spent.
        again = await invitee.post(
            "/v1/admin/invitations/accept",
            {"invitation_token": invitation["invitation_token"]},
        )
        assert again.status_code == 401
        approved = await boss.ok(
            "post", f"/v1/admin/admins/{new.staff_id}/approve", {"reason": "UID verified"}
        )
        assert approved == {"staff_id": new.staff_id, "status": "ACTIVE", "capabilities": []}
        session = await invitee.login(new)
        assert session["staff"]["role"] == "ADMIN"
        assert session["capabilities"] == []
        # Zero permissions: refused everywhere, even reading users.
        denied = await invitee.get("/v1/admin/users")
        assert denied.status_code == 403
        # Delegation is refused for every capability until the owner delegates (D-083).
        refused = await boss.post(
            f"/v1/admin/admins/{new.staff_id}/capabilities",
            {"capability": "support.read", "action": "GRANT", "reason": "Try it"},
        )
        assert refused.status_code == 409
        never = await boss.post(
            f"/v1/admin/admins/{new.staff_id}/capabilities",
            {"capability": "private_overrides.manage", "action": "GRANT", "reason": "No"},
        )
        assert never.status_code == 409
        # Suspension ends the ADMIN's sessions at once; restoration needs a new sign-in.
        await boss.ok(
            "post", f"/v1/admin/admins/{new.staff_id}/suspend", {"reason": "Left the team"}
        )
        assert (await invitee.get("/v1/admin/auth/session")).status_code == 401
        blocked = await invitee.post(
            "/v1/admin/auth/login", {"username": new.username, "password": new.password}
        )
        assert blocked.status_code == 401
        await boss.ok("post", f"/v1/admin/admins/{new.staff_id}/restore", {"reason": "Came back"})
        await invitee.login(new)
        # The Super Admin can never be suspended.
        self_suspend = await boss.post(
            f"/v1/admin/admins/{creds.staff_id}/suspend", {"reason": "No"}
        )
        assert self_suspend.status_code == 409
    rows = await execute(
        db_urls.migrator,
        "SELECT event_type FROM core.admin_user_events e JOIN core.admin_users u "
        "ON u.id = e.admin_user_id WHERE u.role = 'ADMIN' ORDER BY e.created_at",
    )
    assert [row[0] for row in rows] == ["CREATED", "APPROVED", "SUSPENDED", "RESTORED"]
    grants = await execute(db_urls.migrator, "SELECT count(*) FROM core.admin_capability_grants")
    assert grants == [(0,)]


async def test_invitations_can_be_revoked_and_expire(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, boss, _creds), env.client() as invitee:
        invitation = await boss.ok(
            "post",
            "/v1/admin/invitations",
            {
                "email": ADMIN_GMAIL[0],
                "phone": ADMIN_PHONE,
                "expires_in_hours": 1,
                "reason": "Short-lived",
            },
            status=201,
        )
        duplicate = await boss.post(
            "/v1/admin/invitations",
            {
                "email": ADMIN_GMAIL[0],
                "phone": ADMIN_PHONE,
                "expires_in_hours": 1,
                "reason": "Twice",
            },
        )
        assert duplicate.status_code == 409
        not_gmail = await boss.post(
            "/v1/admin/invitations",
            {"email": "x@corp.com", "phone": ADMIN_PHONE, "expires_in_hours": 1, "reason": "No"},
        )
        assert not_gmail.status_code == 422
        listing = await boss.ok(
            "post",
            f"/v1/admin/invitations/{invitation['invitation_id']}/revoke",
            {"reason": "Changed my mind"},
        )
        assert listing["items"][0]["status"] == "REVOKED"
        revoked = await invitee.post(
            "/v1/admin/invitations/accept", {"invitation_token": invitation["invitation_token"]}
        )
        assert revoked.status_code == 401
        later = await boss.ok(
            "post",
            "/v1/admin/invitations",
            {
                "email": ADMIN_GMAIL[0],
                "phone": ADMIN_PHONE,
                "expires_in_hours": 1,
                "reason": "Again",
            },
            status=201,
        )
        env.clock.advance(3601)
        expired = await invitee.post(
            "/v1/admin/invitations/accept", {"invitation_token": later["invitation_token"]}
        )
        assert expired.status_code == 401


# ---- the per-route matrix ----------------------------------------------------------------------
async def test_every_gated_route_admits_super_admin_and_refuses_admin_and_anonymous(
    db_urls: DbUrls,
) -> None:
    routes = _gated_routes()
    assert len(routes) > 100
    async with (
        super_admin(db_urls) as (env, boss, creds),
        env.client() as invitee,
        env.client() as anonymous,
    ):
        admin = await recruit_admin(env, boss, invitee)
        await invitee.login(admin)
        # Even a freshly stepped-up ADMIN holds no capability.
        await invitee.step_up(admin)
        await boss.step_up(creds)
        for method, path in routes:
            denied = await _call(invitee, method, path)
            assert denied.status_code == 403, (method, path, denied.text)
            assert denied.json()["error"]["code"] == "FORBIDDEN", (method, path)
            nobody = await _call(anonymous, method, path)
            assert nobody.status_code == 401, (method, path, nobody.text)
        for method, path in routes:
            allowed = await _call(boss, method, path)
            assert allowed.status_code not in {401, 403}, (method, path, allowed.text)
            assert allowed.status_code < 500, (method, path, allowed.text)
    denials = await execute(
        db_urls.migrator,
        "SELECT count(*) FROM audit.audit_logs WHERE action = 'admin.access_denied'",
    )
    assert denials[0][0] >= len(routes)


async def test_sensitive_routes_need_a_fresh_step_up(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, boss, _creds):
        env.clock.advance(5 * 60 + 1)
        for method, path in (
            ("GET", "/v1/admin/private-overrides"),
            ("GET", "/v1/admin/audit"),
            ("GET", "/v1/admin/verification"),
            ("POST", "/v1/admin/adjustments"),
            ("POST", "/v1/admin/reward-policy"),
            ("POST", "/v1/admin/freezes"),
            ("POST", "/v1/admin/invitations"),
        ):
            response = await _call(boss, method, path)
            assert response.status_code == 403, (method, path)
            assert response.json()["error"]["code"] == "STAFF_STEP_UP_REQUIRED"
        # Ordinary reads stay available without step-up.
        assert (await boss.get("/v1/admin/users")).status_code == 200
        assert (await boss.get("/v1/admin/dashboard")).status_code == 200


async def test_a_licence_record_opens(db_urls: DbUrls) -> None:
    """A licence detail reads its integer version and an unset hash (found on the real stack)."""
    seller = await seed_user(db_urls, "licence_seller")
    buyer = await seed_user(db_urls, "licence_buyer")
    product = await seed_product(db_urls, seller)
    licence = await seed_licence(db_urls, buyer, product, grantor=seller)
    async with super_admin(db_urls) as (_env, boss, _creds):
        response = await boss.get(f"/v1/admin/licenses/{licence.public_id}")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["licence_id"] == licence.public_id
    assert data["licence_version"] == 1
    assert data["licence_hash"] is None


async def test_lookups_never_reveal_existence(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (_env, boss, _creds):
        for path in (
            "/v1/admin/users/USR-AAAAAAAAAAAA",
            "/v1/admin/users/not-an-id",
            "/v1/admin/orders/ORD-AAAAAAAAAAAA",
            "/v1/admin/orders/USR-AAAAAAAAAAAA",
            "/v1/admin/payment-review-cases/CASE-AAAAAAAAAAAA",
            "/v1/admin/refunds/RFD-AAAAAAAAAAAA",
            "/v1/admin/admins/STF-AAAAAAAAAAAA",
            "/v1/admin/support/tickets/TKT-AAAAAAAAAAAA",
            "/v1/admin/licenses/LIC-AAAAAAAAAAAA",
        ):
            response = await boss.get(path)
            assert response.status_code == 404, path
            assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_no_second_approval_exists(db_urls: DbUrls) -> None:
    """D-080 item 2: no approval table, column or threshold remains in the admin data model."""
    rows = await execute(
        db_urls.migrator,
        "SELECT table_schema || '.' || table_name FROM information_schema.tables "
        "WHERE table_name LIKE '%approval%'",
    )
    assert rows == []
    policies = await execute(
        db_urls.migrator,
        "SELECT policy_key FROM core.policy_versions WHERE policy_key LIKE '%approval%'",
    )
    assert policies == []
    async with super_admin(db_urls) as (_env, boss, _creds):
        _ = code_for  # (helpers kept for readers)
        config = await boss.ok("get", "/v1/admin/config")
        assert not any("approval" in item["policy_key"] for item in config["policies"])
