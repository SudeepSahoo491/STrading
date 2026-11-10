"""IAP binds the admin session to its holder's own Google accounts (D-127 item 4)."""

from __future__ import annotations

import httpx2
import pytest
from starlette.types import ASGIApp, Receive, Scope, Send

from strading.staff.iap import IAP_SCOPE_KEY, IapIdentity
from tests.integration.admin_helpers import PRIMARY, SECONDARY, super_admin
from tests.integration.conftest import DbUrls

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
_TEST_HEADER = b"x-test-iap-subject"


class InjectIap:
    """Stands in for ``IapMiddleware`` after a verified assertion (verified in ``test_iap``)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            subject = dict(scope["headers"]).get(_TEST_HEADER)
            if subject is not None:
                scope[IAP_SCOPE_KEY] = IapIdentity(subject=subject.decode(), email="x@gmail.com")
        await self.app(scope, receive, send)


async def test_a_session_works_only_through_its_holders_google_accounts(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, client, _):
        client.http._transport = httpx2.ASGITransport(app=InjectIap(env.app))
        for own in (PRIMARY[1], SECONDARY[1]):
            ok = await client.get("/v1/admin/auth/session", headers={"X-Test-Iap-Subject": own})
            assert ok.status_code == 200
        stranger = await client.get(
            "/v1/admin/auth/session", headers={"X-Test-Iap-Subject": "g-someone-else"}
        )
        assert stranger.status_code == 401
        assert stranger.json()["error"]["code"] == "UNAUTHENTICATED"


async def test_the_google_step_must_use_the_account_iap_admitted(db_urls: DbUrls) -> None:
    async with super_admin(db_urls) as (env, client, creds):
        client.http._transport = httpx2.ASGITransport(app=InjectIap(env.app))

        async def google_step_through_iap(iap_subject: str) -> int:
            client.http.headers["X-Test-Iap-Subject"] = iap_subject
            start = await client.ok(
                "post",
                "/v1/admin/auth/login",
                {"username": creds.username, "password": creds.password},
                status=201,
            )
            flow = start["flow_token"]
            assert (await client.phone(flow, creds.phone)).status_code == 200
            return (await client.google(flow, creds.primary)).status_code

        # IAP admitted the primary account: its Google step passes.
        assert await google_step_through_iap(PRIMARY[1]) == 200
        # IAP admitted another account: the primary Google token is refused.
        assert await google_step_through_iap(SECONDARY[1]) != 200
