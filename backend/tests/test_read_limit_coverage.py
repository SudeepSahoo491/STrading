"""Which routes carry the per-user read limit (owner, Q-061), checked on the real app.

Every authenticated consumer GET route counts against ``api.read.user``, except two that keep
their own, more suitable control: the licence certificate (its certificate bucket, 60 per user
per hour) and Owned Things content streaming (bound to a short-lived content session whose
opening is limited, 240 per user per hour; one viewing can need many range requests). Public
routes and every write route never count as reads.
"""

from __future__ import annotations

from typing import Any, get_args

from fastapi.routing import APIRoute

from strading.api.main import create_api_app
from strading.api.routes import (
    account,
    auth,
    behaviour,
    customer_auth,
    device,
    legal,
    licences,
    listings,
    notifications,
    orders,
    owned,
    payment_destinations,
    products,
    promotions,
    public_config,
    referrals,
    refunds,
    reports,
    reviews,
    rewards,
    support,
)
from strading.auth.dependencies import READ_LIMIT, CurrentAuth
from strading.core.config import Settings
from tests.conftest import make_settings

AUTHENTICATE = get_args(CurrentAuth)[1].dependency
ENFORCE_READ_LIMIT = READ_LIMIT.dependency
EXCLUDED = {
    "/v1/licenses/{license_id}/certificate",
    "/v1/content-sessions/{session_id}/files/{index}",
}


def _calls(dependant: Any) -> list[Any]:
    found: list[Any] = []
    for sub in dependant.dependencies:
        found.append(sub.call)
        found.extend(_calls(sub))
    return found


ROUTERS = (
    account,
    legal,
    auth,
    behaviour,
    customer_auth,  # the public website (D-133), registered only when the site is enabled
    device,  # D-139 key enrolment: public POSTs before any session, so no per-user read limit
    licences,
    listings,
    notifications,
    orders,
    owned,
    payment_destinations,
    products,
    promotions,
    public_config,  # public and served from a cache (D-119), so no per-user read limit
    referrals,
    refunds,
    reports,
    reviews,
    rewards,
    support,
)


def _routes() -> list[tuple[APIRoute, list[Any], list[Any]]]:
    result = []
    for module in ROUTERS:
        for route in module.router.routes:
            assert isinstance(route, APIRoute)
            # Route-level dependencies come first, then the endpoint's own.
            top = [sub.call for sub in route.dependant.dependencies]
            result.append((route, top, _calls(route.dependant)))
    return result


def test_the_routers_checked_here_are_all_the_api_serves() -> None:
    served = create_api_app(make_settings(public_site_enabled=True)).openapi()["paths"]
    checked = {route.path for route, _top, _calls in _routes()}
    assert {path for path in served if path.startswith("/v1/")} == checked


def test_every_authenticated_get_counts_against_the_read_bucket_except_two() -> None:
    limited: set[str] = set()
    authenticated: set[str] = set()
    for route, _top, calls in _routes():
        if "GET" not in (route.methods or set()):
            continue
        if AUTHENTICATE in calls:
            authenticated.add(route.path)
        if ENFORCE_READ_LIMIT in calls:
            limited.add(route.path)
    assert authenticated >= EXCLUDED  # the exclusions are deliberate, not unauthenticated
    assert limited == authenticated - EXCLUDED
    assert "/v1/orders/{order_id}" in limited
    assert "/v1/orders/{order_id}/verification-status" in limited
    assert "/v1/transaction-verification/{order_id}" in limited
    assert "/v1/orders" in limited
    assert {"/health/live", "/health/ready"}.isdisjoint(limited)


def test_the_read_limit_runs_once_first_and_never_on_writes() -> None:
    seen = 0
    for route, top, calls in _routes():
        if ENFORCE_READ_LIMIT not in calls:
            continue
        assert route.methods == {"GET"}, route.path
        assert top[0] is ENFORCE_READ_LIMIT, route.path  # before any other check or lookup
        assert calls.count(ENFORCE_READ_LIMIT) == 1, route.path
        seen += 1
    # every authenticated consumer GET but the two exclusions
    # (+ bonus, D-124; + help resources, D-155)
    assert seen == 44


def test_the_owner_policy_values() -> None:
    defaults = Settings.model_fields
    assert defaults["api_read_limit_per_user"].default == 120
    assert defaults["api_read_window_seconds"].default == 60


def test_no_consumer_route_requires_an_sms_step_up_dependency() -> None:
    """D-130: SMS step-up is never a route-level requirement (no payment-destination change, no
    browsing, estimate or balance view sends an OTP). The only remaining SMS step-up is the
    listing service's price threshold (``listing.step_up``), an owner policy."""
    from strading.auth.dependencies import _current_auth, require_step_up  # noqa: PLC0415

    routes = _routes()
    offenders = [route.path for route, _, calls in routes if require_step_up in calls]
    assert offenders == []
    # Positive control: the walk really sees nested dependencies (no vacuous pass).
    destination_writes = [
        calls
        for route, _, calls in routes
        if route.path.startswith("/v1/payment-destinations")
        and (route.methods or set()) & {"POST", "DELETE"}
    ]
    assert destination_writes
    assert all(_current_auth in calls for calls in destination_writes)
