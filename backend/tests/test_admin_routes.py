"""The admin API's authorization structure, checked on the real app (P10; owner D-080 item 1,
D-083; SECURITY_MODEL §4; engineering D-087).

* Every ``/v1/admin`` route has exactly one gate: a capability (checked centrally), the caller's
  own signed-in session, or a pre-session verification flow (rate limited per IP).
* Every capability named by a route exists; the sensitive ones (🔐 in the security matrix)
  always require a fresh step-up.
* Nothing is delegable to ADMIN in P10; the private override, staff management, configuration,
  feature flags and the global reward policy can never be delegated.
* The consumer API serves no admin route and the admin API serves no consumer route.
"""

from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute

from strading.admin_api import deps
from strading.admin_api.main import create_admin_api_app
from strading.admin_api.routes import ROUTERS
from strading.api.main import create_api_app
from strading.staff.permissions import ALL_CAPABILITIES, DELEGABLE, NEVER_DELEGABLE
from tests.conftest import make_settings

PUBLIC_FLOWS = {
    ("GET", "/v1/admin/auth/config"),
    ("POST", "/v1/admin/bootstrap"),
    ("POST", "/v1/admin/bootstrap/complete"),
    ("POST", "/v1/admin/auth/login"),
    ("POST", "/v1/admin/auth/flow/phone"),
    ("POST", "/v1/admin/auth/flow/google"),
    ("POST", "/v1/admin/auth/flow/authenticator"),
    ("POST", "/v1/admin/auth/flow/authenticator-code"),  # D-120 recovery step
    ("POST", "/v1/admin/auth/login/complete"),
    ("POST", "/v1/admin/auth/android/login/complete"),
    ("POST", "/v1/admin/auth/android/refresh"),
    ("POST", "/v1/admin/recovery"),
    ("POST", "/v1/admin/recovery/request"),
    ("POST", "/v1/admin/recovery/{recovery_id}/complete"),
    ("POST", "/v1/admin/invitations/accept"),
    ("POST", "/v1/admin/invitations/accept/complete"),
}
# 🔐 in the SECURITY_MODEL §4 matrix: these capabilities always need a fresh step-up.
STEP_UP_CAPABILITIES = {
    "users.reveal_phone",
    "freezes.manage",
    "payments.read",
    "payments.decide",
    "refunds.manage",
    "penalties.manage",
    "adjustments.manage",
    "private_overrides.manage",
    "reward_overrides.manage",
    "reward_policy.manage",
    "behaviour.manage",
    "referrals.manage",
    "audit.read",
    "config.manage",
    "feature_flags.manage",
    "staff.manage",
}


def _calls(dependant: Any) -> list[Any]:
    found: list[Any] = []
    for sub in dependant.dependencies:
        found.append(sub.call)
        found.extend(_calls(sub))
    return found


def _gates(route: APIRoute) -> list[tuple[str, Any]]:
    gates = []
    for call in _calls(route.dependant):
        if hasattr(call, deps.CAPABILITY_MARK):
            gates.append(("capability", call))
        elif hasattr(call, deps.SIGNED_IN_MARK):
            gates.append(("signed_in", call))
        elif hasattr(call, deps.PUBLIC_MARK):
            gates.append(("public", call))
    return gates


def _routes() -> list[APIRoute]:
    routes = []
    for router in ROUTERS:
        for route in router.routes:
            assert isinstance(route, APIRoute)
            routes.append(route)
    return routes


def _keys(route: APIRoute) -> set[tuple[str, str]]:
    return {(method, route.path) for method in route.methods or set()}


def test_every_admin_route_has_exactly_one_gate() -> None:
    public: set[tuple[str, str]] = set()
    for route in _routes():
        assert route.path.startswith("/v1/admin/"), route.path
        gates = {kind for kind, _ in _gates(route)}
        assert len(gates) == 1, (route.path, gates)
        if gates == {"public"}:
            public |= _keys(route)
    assert public == PUBLIC_FLOWS


def test_capabilities_exist_and_sensitive_ones_need_step_up() -> None:
    used: set[str] = set()
    for route in _routes():
        for kind, call in _gates(route):
            if kind != "capability":
                continue
            capability = getattr(call, deps.CAPABILITY_MARK)
            assert capability in ALL_CAPABILITIES, (route.path, capability)
            used.add(capability)
            if capability in STEP_UP_CAPABILITIES:
                assert getattr(call, deps.STEP_UP_MARK) is True, (route.path, capability)
    # Every capability is used by at least one route, and every 🔐 one exists.
    assert used == ALL_CAPABILITIES
    assert STEP_UP_CAPABILITIES <= ALL_CAPABILITIES


def test_private_overrides_and_staff_changes_always_need_step_up_even_to_read() -> None:
    for route in _routes():
        if route.path.startswith(("/v1/admin/private-overrides", "/v1/admin/audit")):
            gates = _gates(route)
            assert gates
            assert all(getattr(call, deps.STEP_UP_MARK) for _, call in gates)


def test_nothing_is_delegable_in_p10() -> None:
    assert frozenset() == DELEGABLE  # owner D-083 item 1
    assert NEVER_DELEGABLE <= ALL_CAPABILITIES
    assert "private_overrides.manage" in NEVER_DELEGABLE  # D-080 item 3


def test_the_two_apis_never_share_routes() -> None:
    consumer = create_api_app(make_settings()).openapi()["paths"]
    admin = create_admin_api_app(make_settings(service_name="admin-api")).openapi()["paths"]
    assert not any(path.startswith("/v1/admin") for path in consumer)
    assert all(path.startswith(("/v1/admin/", "/health/")) for path in admin)


def test_admin_mutations_carry_an_idempotency_key_where_money_moves() -> None:
    money_routes = {
        "/v1/admin/payment-review-cases/{case_id}/decision",
        "/v1/admin/orders/{order_id}/cancel",
        "/v1/admin/refunds",
        "/v1/admin/refunds/{refund_id}/complete",
        "/v1/admin/adjustments",
        "/v1/admin/penalties",
        "/v1/admin/freezes",
        "/v1/admin/reward-policy",
        "/v1/admin/reward-overrides",
        "/v1/admin/config",
        "/v1/admin/feature-flags",
    }
    guarded = set()
    for route in _routes():
        for call in _calls(route.dependant):
            if getattr(call, "__qualname__", "").startswith("idempotency.<locals>"):
                guarded.add(route.path)
    assert money_routes <= guarded
