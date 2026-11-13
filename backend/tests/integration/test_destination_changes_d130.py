"""D-130: payment destinations change without an SMS step-up, but every change is the
seller's own, audited with masked values only and announced to the owner."""

from __future__ import annotations

import pytest

from strading.notifications.jobs import run_once as project_notifications
from tests.integration.auth_helpers import INTEGRITY, Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import p6_env
from tests.integration.product_helpers import idem

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _headers(account: Account) -> dict[str, str]:
    return {**bearer(account.access_token), **INTEGRITY, **idem()}


async def test_changes_need_no_otp_and_are_audited_and_announced(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("d130seller")
        intruder = await env.member("d130other")
        steps_before = await execute(
            db_urls.migrator, "SELECT count(*) FROM audit.audit_logs WHERE action = 'auth.step_up'"
        )
        added = await env.api.post(
            "/v1/payment-destinations",
            seller,
            {
                "type": "BANK",
                "beneficiary_name": "Rahul Sharma",
                "account_number": "123456789012",
                "ifsc": "HDFC0001234",
            },
        )
        assert added.status_code == 201, added.text
        destination = added.json()["data"]["destination_id"]
        # Another customer can never remove (or see) it: object-level authorization.
        stolen = await env.api.client.request(
            "DELETE",
            f"/v1/payment-destinations/{destination}",
            headers=_headers(intruder),
        )
        assert stolen.status_code == 404
        removed = await env.api.client.request(
            "DELETE", f"/v1/payment-destinations/{destination}", headers=_headers(seller)
        )
        assert removed.status_code == 200, removed.text
        # No OTP step-up happened anywhere in this flow.
        steps_after = await execute(
            db_urls.migrator, "SELECT count(*) FROM audit.audit_logs WHERE action = 'auth.step_up'"
        )
        assert steps_after == steps_before
        # Audited before and after, masked: never the full account number.
        audit = await execute(
            db_urls.migrator,
            "SELECT action, coalesce(after_snapshot::text, '') "
            "|| coalesce(before_snapshot::text, '') "
            "FROM audit.audit_logs WHERE resource_id = :d ORDER BY created_at",
            {"d": destination},
        )
        assert [row[0] for row in audit] == [
            "payment_destination.created",
            "payment_destination.removed",
        ]
        assert all("123456789012" not in row[1] for row in audit)
        # The owner is told in the Message Box (security alert), once per change.
        async with database(db_urls.admin) as jobs_db:
            await project_notifications(jobs_db)
        notices = await execute(
            db_urls.migrator,
            "SELECT n.template_code, n.category FROM core.notifications n "
            "JOIN core.users u ON u.id = n.user_id WHERE u.public_id = :u",
            {"u": seller.public_id},
        )
        alerts = [row for row in notices if row[0] == "PAYMENT_DESTINATION_CHANGED"]
        assert len(alerts) == 2
        assert {row[1] for row in alerts} == {"SECURITY"}
