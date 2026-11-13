"""Product reports (PDF §11, §33; owner decisions D-048, D-076 item 9; D-077): a report opens or
joins a non-blocking review case and records a signal; it proves nothing and punishes nobody.
Only staff can make a case blocking, which holds the product's listings."""

from __future__ import annotations

from typing import Any

import pytest

from strading.core.errors import AppError
from strading.reports import staff as report_staff
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import execute, expect_sqlstate, set_user_status
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import P6Env, listing_for_sale, p6_env
from tests.integration.p8_helpers import ADMIN, SUPER, admin_session

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def _report(
    env: P6Env, account: Account, product: str, body: dict[str, Any] | None = None
) -> Any:
    return await env.api.client.post(
        f"/v1/products/{product}/report",
        json=body or {"category": "COPYRIGHT_INFRINGEMENT", "reason": "This is my photo."},
        headers=bearer(account.access_token),
    )


async def _published(env: P6Env) -> tuple[Account, str, str]:
    seller = await env.member("reportedseller")
    listing = await listing_for_sale(env, seller)
    detail = (await env.api.get(f"/v1/listings/{listing}", seller)).json()["data"]
    return seller, listing, str(detail["product_id"])


async def test_a_report_opens_a_case_and_punishes_nobody(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, listing, product = await _published(env)
        reporter, second = await env.member("reporter1"), await env.member("reporter2")
        first = await _report(env, reporter, product)
        assert first.status_code == 200, first.text
        data = first.json()["data"]
        assert data["report_id"].startswith("RPT-")
        assert data["status"] == "OPEN"
        # Repeating returns the same open report; another reporter joins the same case.
        again = await _report(env, reporter, product)
        assert again.json()["data"]["report_id"] == data["report_id"]
        assert (await _report(env, second, product)).status_code == 200
        cases = await execute(
            db_urls.migrator,
            "SELECT reason_code, blocking, status FROM core.risk_review_cases",
        )
        assert cases == [("PRODUCT_REPORT", False, "OPEN")]
        reports = await execute(db_urls.migrator, "SELECT count(*) FROM core.content_reports")
        assert reports == [(2,)]
        signals = await execute(
            db_urls.migrator,
            "SELECT signal_code, severity FROM core.fraud_signals WHERE product_id IS NOT NULL",
        )
        assert signals == [("PRODUCT_REPORTED", "LOW"), ("PRODUCT_REPORTED", "LOW")]
        # No automatic effect: the listing stays published, the seller stays active.
        status = await execute(
            db_urls.migrator,
            "SELECT status FROM core.listings WHERE public_id = :p",
            {"p": listing},
        )
        assert status == [("PUBLISHED",)]
        seller_status = await execute(
            db_urls.migrator,
            "SELECT status FROM core.users WHERE public_id = :p",
            {"p": seller.public_id},
        )
        assert seller_status == [("ACTIVE",)]


async def test_who_may_report_what(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, listing, product = await _published(env)
        reporter = await env.member("carefulreporter")
        assert (await _report(env, seller, product)).json()["error"]["code"] == "CONFLICT_STATE"
        unapproved = await seed_product(
            db_urls, await user_id(db_urls, seller.public_id), status="DRAFT"
        )
        assert (await _report(env, reporter, unapproved.public_id)).status_code == 404
        assert (await _report(env, reporter, "PRD-0000000000ZZ")).status_code == 404
        bad = await _report(env, reporter, product, {"category": "SPAM", "reason": "x"})
        assert bad.status_code == 422
        extra = await _report(
            env, reporter, product, {"category": "FRAUD", "reason": "x", "verified": True}
        )
        assert extra.status_code == 422
        other_listing = await listing_for_sale(env, await env.member("otherseller"))
        wrong = await _report(
            env,
            reporter,
            product,
            {"category": "FRAUD", "reason": "x", "listing_id": other_listing},
        )
        assert wrong.status_code == 404
        anonymous = await env.api.client.post(
            f"/v1/products/{product}/report", json={"category": "FRAUD", "reason": "x"}
        )
        assert anonymous.status_code == 401
        await set_user_status(
            db_urls.migrator, "FROZEN", user_id=await user_id(db_urls, reporter.public_id)
        )
        restricted = await _report(env, reporter, product)
        assert restricted.json()["error"]["code"] == "ACCOUNT_RESTRICTED"
        del listing


async def test_an_upheld_report_blocks_the_product_and_tells_the_seller(db_urls: DbUrls) -> None:
    """D-118: the listing is cancelled, its reserved capacity returns, and the seller gets the
    reason in the Message Box."""
    async with p6_env(db_urls) as env:
        reporter = await env.member("blockreporter")
        _seller, listing, product = await _published(env)
        assert (await _report(env, reporter, product)).status_code == 200
        case = (await execute(db_urls.migrator, "SELECT public_id FROM core.risk_review_cases"))[0][
            0
        ]
        async with admin_session(db_urls) as session:
            with pytest.raises(AppError):
                await report_staff.close(
                    session,
                    SUPER,
                    case_public_id=case,
                    outcome="REJECTED",
                    reason="No",
                    block_product=True,
                )
        async with admin_session(db_urls) as session:
            await report_staff.close(
                session,
                SUPER,
                case_public_id=case,
                outcome="RESOLVED",
                reason="Stolen from another creator",
                block_product=True,
            )
        status = await execute(
            db_urls.migrator,
            "SELECT l.status, p.status FROM core.listings l "
            "JOIN core.products p ON p.id = l.product_id WHERE l.public_id = :p",
            {"p": listing},
        )
        assert status == [("CANCELLED", "FROZEN")]
        active = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM ledger.resale_capacity_reservations r "
            "JOIN core.listings l ON l.id = r.listing_id WHERE l.public_id = :p AND NOT EXISTS "
            "(SELECT 1 FROM ledger.resale_capacity_reservation_closures c "
            "WHERE c.reservation_id = r.id)",
            {"p": listing},
        )
        assert active == [(0,)]
        event = await execute(
            db_urls.migrator,
            "SELECT payload->>'reason' FROM ops.outbox_events WHERE event_type = 'listing.blocked'",
        )
        assert event == [("Stolen from another creator",)]


async def test_staff_may_make_a_case_blocking_which_holds_the_listings(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        _, listing, product = await _published(env)
        reporter = await env.member("claimant")
        assert (await _report(env, reporter, product)).status_code == 200
        case = (await execute(db_urls.migrator, "SELECT public_id FROM core.risk_review_cases"))[0][
            0
        ]

        async def escalate(principal: object) -> list[str]:
            async with admin_session(db_urls) as session:
                return await report_staff.escalate(
                    session,
                    principal,
                    case_public_id=case,
                    status="ACTION_REQUIRED",
                    blocking=True,
                    reason="Credible copyright claim with evidence",
                )

        with pytest.raises(AppError) as denied:
            await escalate(ADMIN)
        assert denied.value.code.value == "FORBIDDEN"
        assert await escalate(SUPER) == [listing]
        status = await execute(
            db_urls.migrator,
            "SELECT status FROM core.listings WHERE public_id = :p",
            {"p": listing},
        )
        assert status == [("FROZEN",)]
        async with admin_session(db_urls) as session:
            await report_staff.close(
                session, SUPER, case_public_id=case, outcome="RESOLVED", reason="Removed"
            )
        reports = await execute(db_urls.migrator, "SELECT status FROM core.content_reports")
        assert reports == [("RESOLVED",)]
        # The consumer API can only open non-blocking report cases.
        product_id = (
            await execute(
                db_urls.migrator,
                "SELECT product_id FROM core.listings WHERE public_id = :p",
                {"p": listing},
            )
        )[0][0]
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.risk_review_cases (id, public_id, subject_type, subject_id, "
            f"reason_code, blocking) VALUES (gen_random_uuid(), 'CASE-000000000000', 'PRODUCT', "
            f"'{product_id}', 'PRODUCT_REPORT', true)",
            "42501",
        )
