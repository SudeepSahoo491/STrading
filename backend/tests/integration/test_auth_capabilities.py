"""Capabilities and the terms gate (PDF §0A, §4; D-031) against real PostgreSQL.

The consent policy is published through runtime configuration exactly as an admin would.
The document names and versions below are test fixtures, not real legal documents.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import APIRouter, Depends, FastAPI

from strading.audit.writer import Actor
from strading.auth.capabilities import CONSENT_POLICY_KEY
from strading.auth.context import AuthContext
from strading.auth.dependencies import require_capability
from strading.core.envelope import SuccessEnvelope, success
from strading.runtime_config import publish_policy_version
from tests.integration.auth_helpers import Account, AuthApi, api_client, bearer, build_app
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute, set_user_status

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ALICE = "+919876543210"
POLICY: dict[str, Any] = {
    "documents": {
        "TERMS": "t-1",
        "PRIVACY": "p-1",
        "BEHAVIOUR_RULES": "b-1",
        "SELLER_TERMS": "s-1",
    },
    "capabilities": {
        "can_buy": ["TERMS", "PRIVACY", "BEHAVIOUR_RULES"],
        "can_sell": ["TERMS", "PRIVACY", "BEHAVIOUR_RULES", "SELLER_TERMS"],
        "can_create": ["TERMS", "PRIVACY", "BEHAVIOUR_RULES", "SELLER_TERMS"],
    },
}


def _gated_routes() -> APIRouter:
    router = APIRouter(prefix="/v1/__test__")

    @router.post("/buy")
    async def buy(
        auth: AuthContext = Depends(require_capability("can_buy")),  # noqa: B008
    ) -> SuccessEnvelope[dict[str, str]]:
        return success({"buyer": auth.user_public_id})

    @router.post("/sell")
    async def sell(
        auth: AuthContext = Depends(require_capability("can_sell")),  # noqa: B008
    ) -> SuccessEnvelope[dict[str, str]]:
        return success({"seller": auth.user_public_id})

    return router


@pytest.fixture
async def api(db_urls: DbUrls) -> AsyncIterator[AuthApi]:
    async with database(db_urls.app, pool_size=10) as db:
        app: FastAPI = build_app(db)
        app.include_router(_gated_routes())
        async with api_client(app) as client:
            yield client


async def _publish(db_urls: DbUrls, params: dict[str, Any]) -> None:
    async with database(db_urls.admin) as db, db.transaction() as session:
        await publish_policy_version(
            session,
            policy_key=CONSENT_POLICY_KEY,
            params=params,
            effective_from=datetime.now(UTC) - timedelta(seconds=1),
            actor=Actor("ADMIN", "ADM-TEST"),
            reason="test policy",
        )


async def _accept(api: AuthApi, account: Account, document: str, version: str) -> Any:
    return await api.client.post(
        "/v1/consents",
        json={"document_type": document, "version": version},
        headers=bearer(account.access_token),
    )


async def _me(api: AuthApi, account: Account) -> dict[str, Any]:
    response = await api.client.get("/v1/me", headers=bearer(account.access_token))
    data: dict[str, Any] = response.json()["data"]
    return data


async def test_without_a_published_policy_every_capability_is_off(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")

    me = await _me(api, alice)
    buy = await api.client.post("/v1/__test__/buy", headers=bearer(alice.access_token))

    assert me["capabilities"] == {"can_buy": False, "can_sell": False, "can_create": False}
    assert me["terms_required"] == []
    assert buy.status_code == 503  # fail closed: the platform has not published its terms


async def test_capabilities_follow_accepted_terms(api: AuthApi, db_urls: DbUrls) -> None:
    await _publish(db_urls, POLICY)
    alice = await api.sign_up(ALICE, "alice")

    me = await _me(api, alice)
    assert [d["document_type"] for d in me["terms_required"]] == [
        "TERMS",
        "PRIVACY",
        "BEHAVIOUR_RULES",
        "SELLER_TERMS",
    ]
    blocked = await api.client.post("/v1/__test__/buy", headers=bearer(alice.access_token))
    assert blocked.json()["error"]["code"] == "TERMS_NOT_ACCEPTED"

    for document in ("TERMS", "PRIVACY", "BEHAVIOUR_RULES"):
        assert (
            await _accept(api, alice, document, POLICY["documents"][document])
        ).status_code == 200

    me = await _me(api, alice)
    assert me["capabilities"] == {"can_buy": True, "can_sell": False, "can_create": False}
    assert (
        await api.client.post("/v1/__test__/buy", headers=bearer(alice.access_token))
    ).status_code == 200
    sell = await api.client.post("/v1/__test__/sell", headers=bearer(alice.access_token))
    assert sell.json()["error"]["code"] == "TERMS_NOT_ACCEPTED"

    await _accept(api, alice, "SELLER_TERMS", "s-1")
    me = await _me(api, alice)
    assert me["capabilities"] == {"can_buy": True, "can_sell": True, "can_create": True}
    assert me["terms_required"] == []


async def test_only_the_current_version_can_be_accepted(api: AuthApi, db_urls: DbUrls) -> None:
    await _publish(db_urls, POLICY)
    alice = await api.sign_up(ALICE, "alice")

    old = await _accept(api, alice, "TERMS", "t-0")
    unpublished = await _accept(api, alice, "LICENCE_TERMS", "l-1")
    twice = [await _accept(api, alice, "TERMS", "t-1") for _ in range(2)]

    assert old.json()["error"]["details"] == [
        {"loc": "body.version", "type": "not_current_version"}
    ]
    assert unpublished.json()["error"]["details"][0]["type"] == "not_published"
    assert [r.status_code for r in twice] == [200, 200]
    records = await execute(db_urls.migrator, "SELECT count(*) FROM core.consent_records")
    audits = await execute(
        db_urls.migrator, "SELECT count(*) FROM audit.audit_logs WHERE action = 'consent.accepted'"
    )
    assert records == audits == [(1,)]


async def test_a_new_terms_version_requires_acceptance_again(api: AuthApi, db_urls: DbUrls) -> None:
    await _publish(db_urls, POLICY)
    alice = await api.sign_up(ALICE, "alice")
    for document, version in POLICY["documents"].items():
        await _accept(api, alice, document, version)
    assert (await _me(api, alice))["capabilities"]["can_buy"] is True

    await _publish(db_urls, {**POLICY, "documents": {**POLICY["documents"], "TERMS": "t-2"}})

    me = await _me(api, alice)
    assert me["capabilities"] == {"can_buy": False, "can_sell": False, "can_create": False}
    assert me["terms_required"] == [{"document_type": "TERMS", "version": "t-2"}]


# PERMANENTLY_RESTRICTED is retired: there is no permanent restriction (D-076 item 2).
@pytest.mark.parametrize("status", ["FROZEN", "BLOCKED", "SUSPENDED"])
async def test_restricted_accounts_have_no_capabilities(
    api: AuthApi, db_urls: DbUrls, status: str
) -> None:
    await _publish(db_urls, POLICY)
    alice = await api.sign_up(ALICE, "alice")
    for document, version in POLICY["documents"].items():
        await _accept(api, alice, document, version)
    await set_user_status(db_urls.migrator, status)

    me = await _me(api, alice)
    buy = await api.client.post("/v1/__test__/buy", headers=bearer(alice.access_token))

    assert me["status"] == status  # still signed in: the app shows the restricted screen
    assert me["capabilities"] == {"can_buy": False, "can_sell": False, "can_create": False}
    assert buy.json()["error"]["code"] == "ACCOUNT_RESTRICTED"


async def test_a_malformed_policy_fails_closed(api: AuthApi, db_urls: DbUrls) -> None:
    await _publish(db_urls, {"documents": {"TERMS": "t-1"}, "capabilities": {"can_buy": ["TERMS"]}})
    alice = await api.sign_up(ALICE, "alice")

    me = await _me(api, alice)

    assert me["capabilities"] == {"can_buy": False, "can_sell": False, "can_create": False}


async def test_clients_cannot_claim_capabilities(api: AuthApi) -> None:
    alice = await api.sign_up(ALICE, "alice")
    forged = await api.client.post(
        "/v1/consents",
        json={"document_type": "TERMS", "version": "t-1", "capabilities": {"can_sell": True}},
        headers=bearer(alice.access_token),
    )
    assert forged.status_code == 422
