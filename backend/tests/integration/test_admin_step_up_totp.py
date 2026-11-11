"""Super Admin privileged actions use the action password and a fresh authenticator code, never
an SMS (D-121; owner policy 2026-11-11): wrong or missing codes are refused server-side, a valid
one works, and the step-up never takes a phone token or writes a code to the audit log."""

from __future__ import annotations

import pytest

from tests.integration.admin_helpers import ACTION_PASSWORD, code_for, super_admin
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
STEP_UP = "/v1/admin/auth/step-up"


async def test_privileged_step_up_needs_a_valid_authenticator_code_and_no_sms(
    db_urls: DbUrls,
) -> None:
    async with super_admin(db_urls) as (env, client, creds):
        env.clock.advance(31)
        wrong = await client.post(
            STEP_UP, {"action_password": ACTION_PASSWORD, "totp_code": "000000"}
        )
        assert wrong.status_code == 401
        missing = await client.post(STEP_UP, {"action_password": ACTION_PASSWORD})
        assert missing.status_code == 422
        # A phone (Firebase) token is not part of this step at all: refused as an unknown field.
        phone = await client.post(
            STEP_UP,
            {
                "action_password": ACTION_PASSWORD,
                "totp_code": code_for(creds.totp_secret, env.clock),
                "firebase_id_token": "anything",
            },
        )
        assert phone.status_code == 422
        env.clock.advance(31)
        valid_code = code_for(creds.totp_secret, env.clock)
        ok = await client.post(
            STEP_UP, {"action_password": ACTION_PASSWORD, "totp_code": valid_code}
        )
        assert ok.status_code == 200, ok.text
        logged = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM audit.audit_logs WHERE coalesce(after_snapshot::text, '') "
            "|| coalesce(before_snapshot::text, '') || coalesce(reason, '') LIKE :c",
            {"c": f"%{valid_code}%"},
        )
        assert logged[0][0] == 0  # the code is never written to the audit log
