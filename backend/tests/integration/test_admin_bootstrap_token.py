"""The one-time bootstrap token: one hour, single use, unusable after expiry or an interrupted
bootstrap, and no new token once the Super Admin exists (D-082 item 7; D-127 bootstrap delivery)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from strading.staff.auth import issue_bootstrap_token
from tests.integration.admin_helpers import AdminEnv, admin_env, bootstrap
from tests.integration.conftest import DbUrls

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _one_hour_token(env: AdminEnv) -> str:
    async with env.db.transaction() as session:
        return await issue_bootstrap_token(session, now=env.clock.now, ttl=timedelta(hours=1))


async def test_an_expired_token_is_refused(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        token = await _one_hour_token(env)
        env.clock.advance(3601)
        expired = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
        assert expired.status_code == 401
        assert expired.json()["error"]["code"] == "ADMIN_FLOW_INVALID"


async def test_an_interrupted_bootstrap_spends_the_token_and_a_new_one_is_needed(
    db_urls: DbUrls,
) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        token = await _one_hour_token(env)
        started = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
        assert started.status_code == 201  # then abandoned: no factor is ever completed
        again = await client.post("/v1/admin/bootstrap", {"bootstrap_token": token})
        assert again.status_code == 401  # the interrupted token can never be resumed
        assert (await bootstrap(env, client)).staff_id.startswith("STF-")  # a fresh token works


async def test_no_token_can_be_issued_once_the_super_admin_exists(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await bootstrap(env, client)
        with pytest.raises(RuntimeError):
            await _one_hour_token(env)


async def test_a_garbage_or_missing_token_is_refused(db_urls: DbUrls) -> None:
    async with admin_env(db_urls) as env, env.client() as client:
        await _one_hour_token(env)
        for body in ({"bootstrap_token": "not-the-token"}, {}):
            refused = await client.post("/v1/admin/bootstrap", body)
            assert refused.status_code in (401, 422)
