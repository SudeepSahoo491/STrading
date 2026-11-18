"""The in-app update prompt (change request #18, D-146): ``app.update`` -> /v1/config/public."""

from __future__ import annotations

import pytest

from strading.audit.writer import Actor
from strading.runtime_config import RuntimeConfigError, set_remote_config
from strading.runtime_config.service import APP_UPDATE_KEY
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database
from tests.integration.order_helpers import P6Env, p6_env

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SUPER = Actor("ADMIN", "ADM-SUPER0000001")
DOWNLOAD = "https://storage.googleapis.com/strading-test-apk/STrading.apk"


async def _publish(db_urls: DbUrls, env: P6Env, latest: int, minimum: int) -> None:
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        await set_remote_config(
            session,
            key=APP_UPDATE_KEY,
            value={"latest_version_code": latest, "minimum_version_code": minimum},
            actor=SUPER,
            reason="test",
        )
    env.app.state.app_update_cache.clear()


async def _public(env: P6Env) -> dict[str, object] | None:
    response = await env.api.client.get("/v1/config/public")
    assert response.status_code == 200
    value: dict[str, object] | None = response.json()["data"]["app_update"]
    return value


async def test_the_prompt_appears_only_with_a_published_update_and_a_download_link(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        settings = env.app.state.settings
        env.app.state.settings = settings.model_copy(update={"customer_apk_download_url": DOWNLOAD})
        assert await _public(env) is None  # nothing published yet

        await _publish(db_urls, env, latest=3, minimum=2)
        assert await _public(env) == {
            "latest_version_code": 3,
            "minimum_version_code": 2,
            "download_url": DOWNLOAD,
        }

        await _publish(db_urls, env, latest=4, minimum=4)
        assert await _public(env) == {
            "latest_version_code": 4,
            "minimum_version_code": 4,
            "download_url": DOWNLOAD,
        }

        # No download link in this environment: no prompt (it would have nowhere to send).
        env.app.state.settings = settings.model_copy(update={"customer_apk_download_url": None})
        env.app.state.app_update_cache.clear()
        assert await _public(env) is None


@pytest.mark.parametrize(
    "value",
    [
        {"latest_version_code": 2, "minimum_version_code": 3},  # minimum newer than latest
        {"latest_version_code": 0, "minimum_version_code": 0},
        {"latest_version_code": "3", "minimum_version_code": 1},
        {"latest_version_code": True, "minimum_version_code": 1},
        {"latest_version_code": 3},
        {"latest_version_code": 3, "minimum_version_code": 1, "url": "https://x"},
        "3",
    ],
)
async def test_invalid_values_are_refused(db_urls: DbUrls, value: object) -> None:
    async with database(db_urls.admin) as admin, admin.transaction() as session:
        with pytest.raises(RuntimeConfigError):
            await set_remote_config(
                session, key=APP_UPDATE_KEY, value=value, actor=SUPER, reason="test"
            )
