"""The P8 listing checks (PDF §6 condition 7, §40, §75, §76; owner decisions D-049 item 9,
D-051 item 3, D-076 item 5; D-077): behaviour restriction, fraud risk (statistical price
anomaly, rapid price jumps, listing and seller signals) and blocking cases. "Awaiting checks" is
never discoverable. Owner D-158 (2026-11-27): the fraud-risk classification is recorded for
SUPER_ADMIN only and never holds a listing; listings it held earlier are released."""

from __future__ import annotations

import pytest

from strading.accounts import status as account_status
from strading.audit.writer import Actor
from strading.core.errors import AppError
from strading.fraud import listing_checks, risk
from strading.listings.controls import P8_CONTROLS
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.listing_helpers import listing_uuid, seed_product, user_id
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    fund_capacity,
    listing_for_sale,
    owner_sql,
    p6_env,
)
from tests.integration.p8_helpers import ADMIN, PRICE, SUPER, admin_session
from tests.integration.product_helpers import publish
from tests.integration.referral_helpers import completed_purchase

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

RISK = {
    "price_lookback_days": 90,
    "price_min_sample": 30,
    "price_medium_z_x100": 300,
    "price_high_z_x100": 500,
    "jump_window_days": 30,
    "jump_medium_bps": 20_000,
    "jump_high_bps": 40_000,
    "signal_lookback_days": 30,
    "mediums_for_high": 2,
    "referral_burst_count": 5,
    "referral_burst_hours": 24,
    "device_cluster_accounts": 3,
    "destination_cluster_accounts": 2,
    "accumulation_window_days": 7,
    "commission_accumulation_paise": 1_000_000,
    "reward_accumulation_paise": 2_000_000,
    "payment_abuse_window_days": 30,
    "payment_abuse_help_requests": 3,
}


async def _awaiting(env: P6Env, seller: Account, price: int, product_type: str = "PHOTO") -> str:
    await fund_capacity(env, seller, price)
    product = await seed_product(
        env.db_urls, await user_id(env.db_urls, seller.public_id), product_type=product_type
    )
    created = await env.api.original(seller, product, price)
    assert created.status_code == 201, created.text
    listing = str(created.json()["data"]["listing_id"])
    published = await env.api.publish(seller, listing)
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status"] == "PENDING_CONTROLS"
    return listing


async def _run(db_urls: DbUrls) -> int:
    async with database(db_urls.admin) as db:
        return await listing_checks.run_listing_checks(db)


async def _listing(db_urls: DbUrls, public_id: str) -> tuple[str, dict[str, str]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT l.status, (SELECT jsonb_object_agg(control_code, result) FROM ("
        "SELECT DISTINCT ON (control_code) control_code, result FROM core.listing_control_results "
        "WHERE listing_id = l.id ORDER BY control_code, id DESC) c) "
        "FROM core.listings l WHERE l.public_id = :p",
        {"p": public_id},
    )
    return str(rows[0][0]), dict(rows[0][1])


async def _assessment(db_urls: DbUrls, public_id: str) -> tuple[str, str, str, int]:
    rows = await execute(
        db_urls.migrator,
        "SELECT a.price_anomaly, a.price_jump, a.classification, a.sample_size "
        "FROM core.listing_risk_assessments a JOIN core.listings l ON l.id = a.listing_id "
        "WHERE l.public_id = :p ORDER BY a.created_at DESC LIMIT 1",
        {"p": public_id},
    )
    return rows[0][0], rows[0][1], rows[0][2], int(rows[0][3])


async def _discoverable(env: P6Env, viewer: Account, listing: str) -> bool:
    items = (await env.api.discover(viewer)).json()["data"]["items"]
    return any(item["listing_id"] == listing for item in items)


async def test_awaiting_checks_is_not_discoverable_until_every_check_passes(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        seller, viewer = await env.member("checkseller"), await env.member("checkviewer")
        # The highest listing price with no history: no category limit, no invented price.
        listing = await _awaiting(env, seller, 10_000 * RUPEE)
        assert not await _discoverable(env, viewer, listing)
        assert await _run(db_urls) >= 1
        status, controls = await _listing(db_urls, listing)
        assert status == "PUBLISHED"
        assert {k: v for k, v in controls.items() if k in P8_CONTROLS} == {
            "BEHAVIOUR_RESTRICTIONS": "PASSED",
            "FRAUD_RISK": "PASSED",
            "BLOCKING_CASES": "PASSED",
        }
        assert await _assessment(db_urls, listing) == (
            "INSUFFICIENT_DATA",
            "NOT_APPLICABLE",
            "LOW",
            0,
        )
        assert await _discoverable(env, viewer, listing)
        assert await _run(db_urls) == 0  # evaluated once


async def test_a_restricted_seller_fails_the_behaviour_check(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("restrictedseller")
        listing = await _awaiting(env, seller, PRICE)
        async with admin_session(db_urls) as session:
            await account_status.restrict(
                session,
                user_id=await user_id(db_urls, seller.public_id),
                source="ADMIN_DECISION",
                case_type=None,
                case_id=None,
                reason="Selling restriction (test)",
                actor=Actor("ADMIN", "STF-ADMIN"),
            )
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert status == "FROZEN"
        assert controls["BEHAVIOUR_RESTRICTIONS"] == "FAILED"


async def test_an_open_blocking_case_holds_the_listing(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("blockedseller")
        listing = await _awaiting(env, seller, PRICE)
        product = (
            await execute(
                db_urls.migrator,
                "SELECT product_id FROM core.listings WHERE public_id = :p",
                {"p": listing},
            )
        )[0][0]
        async with admin_session(db_urls) as session:
            await risk.open_case(
                session,
                subject_type="PRODUCT",
                subject_id=product,
                reason_code="COPYRIGHT_CLAIM",
                risk_class=None,
                blocking=True,
                detail={},
                actor=Actor("ADMIN", "STF-ADMIN"),
            )
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert status == "FROZEN"
        assert controls["BLOCKING_CASES"] == "FAILED"
        assert controls["FRAUD_RISK"] == "PASSED"


async def _no_listing_cases(db_urls: DbUrls) -> None:
    cases = await execute(
        db_urls.migrator,
        "SELECT count(*) FROM core.risk_review_cases WHERE subject_type = 'LISTING'",
    )
    assert cases == [(0,)]


async def test_a_statistically_abnormal_price_is_recorded_but_never_held(db_urls: DbUrls) -> None:
    # Owner D-158: the HIGH classification is kept for SUPER_ADMIN; the listing goes live.
    async with p6_env(db_urls) as env:
        await publish(db_urls, "fraud.risk", {**RISK, "price_min_sample": 5})
        for n in range(5):  # other sellers' published photos around ₹200
            await listing_for_sale(env, await env.member(f"peer{n}"), price=(200 + n) * RUPEE)
        seller, viewer = await env.member("outlierseller"), await env.member("outlierviewer")
        listing = await _awaiting(env, seller, 10_000 * RUPEE)
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert (status, controls["FRAUD_RISK"]) == ("PUBLISHED", "PASSED")
        anomaly, _, classification, sample = await _assessment(db_urls, listing)
        assert (anomaly, classification, sample) == ("HIGH", "HIGH", 5)
        assert await _discoverable(env, viewer, listing)
        await _no_listing_cases(db_urls)
        seller_status = await execute(
            db_urls.migrator,
            "SELECT status FROM core.users WHERE public_id = :p",
            {"p": seller.public_id},
        )
        assert seller_status == [("ACTIVE",)]


async def _hold_the_old_way(db_urls: DbUrls, listing: str) -> str:
    """A listing as the earlier rule left it: FRAUD_RISK failed, FROZEN, an open blocking
    FRAUD_RISK_HIGH case."""
    from strading.listings import lifecycle  # noqa: PLC0415

    listing_id = await listing_uuid(db_urls, listing)
    async with admin_session(db_urls) as session:
        _, case, _ = await risk.open_case(
            session,
            subject_type="LISTING",
            subject_id=listing_id,
            reason_code="FRAUD_RISK_HIGH",
            risk_class="HIGH",
            blocking=True,
            detail={},
            actor=listing_checks.ACTOR,
        )
        held = await lifecycle.record_control_results(
            session,
            listing_id=listing_id,
            results=[
                ("BEHAVIOUR_RESTRICTIONS", "PASSED", "P8"),
                ("FRAUD_RISK", "FAILED", "P8"),
                ("BLOCKING_CASES", "PASSED", "P8"),
            ],
            actor=listing_checks.ACTOR,
        )
    assert held == "FROZEN"
    return case


async def test_a_listing_held_by_the_earlier_rule_is_released(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, viewer = await env.member("heldseller"), await env.member("heldviewer")
        listing = await _awaiting(env, seller, PRICE)
        case = await _hold_the_old_way(db_urls, listing)
        assert not await _discoverable(env, viewer, listing)
        assert await _run(db_urls) == 1
        status, controls = await _listing(db_urls, listing)
        assert (status, controls["FRAUD_RISK"]) == ("PUBLISHED", "PASSED")
        assert await _discoverable(env, viewer, listing)
        decided = await execute(
            db_urls.migrator,
            "SELECT status, blocking, decision, decided_by FROM core.risk_review_cases "
            "WHERE public_id = :c",
            {"c": case},
        )
        assert decided == [("RESOLVED", False, "RELEASED_NO_RISK_HOLD", "D-158")]
        audit = await execute(
            db_urls.migrator,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'risk.listing_hold_released' "
            "AND resource_id = :c",
            {"c": case},
        )
        assert audit == [(1,)]
        assert await _run(db_urls) == 0  # nothing left to release


async def test_only_super_admin_decides_a_case_the_earlier_rule_opened(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, viewer = await env.member("decidedseller"), await env.member("decidedviewer")
        listing = await _awaiting(env, seller, PRICE)
        case = await _hold_the_old_way(db_urls, listing)

        async def decide(principal: object) -> str:
            async with admin_session(db_urls) as session:
                return await listing_checks.decide_listing_review(
                    session, principal, case_public_id=case, approve=True, reason="Reviewed"
                )

        with pytest.raises(AppError) as denied:
            await decide(ADMIN)
        assert denied.value.code.value == "FORBIDDEN"
        assert await decide(SUPER) == "PUBLISHED"
        assert await _discoverable(env, viewer, listing)
        assert await _run(db_urls) == 0  # already decided: nothing to release


async def test_a_released_listing_stays_held_when_another_control_fails(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("stillheld")
        listing = await _awaiting(env, seller, PRICE)
        await _hold_the_old_way(db_urls, listing)
        async with admin_session(db_urls) as session:
            await account_status.restrict(
                session,
                user_id=await user_id(db_urls, seller.public_id),
                source="ADMIN_DECISION",
                case_type=None,
                case_id=None,
                reason="Selling restriction (test)",
                actor=Actor("ADMIN", "STF-ADMIN"),
            )
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert status == "FROZEN"
        assert (controls["FRAUD_RISK"], controls["BEHAVIOUR_RESTRICTIONS"]) == ("PASSED", "FAILED")


async def test_the_super_admin_signal_list_hides_low_signals_unless_asked(
    db_urls: DbUrls,
) -> None:
    from strading.admin_api.routes.moderation import list_fraud_signals  # noqa: PLC0415

    async with p6_env(db_urls) as env:
        member = await env.member("noisyphone")
        for code, severity in (("SESSION_NETWORK_CHANGED", "LOW"), ("RECIPROCAL_TRADE", "HIGH")):
            await owner_sql(
                db_urls,
                "INSERT INTO core.fraud_signals (id, user_id, signal_code, severity, blocking, "
                "score, detail) SELECT gen_random_uuid(), u.id, :c, :s, false, 10, '{}'::jsonb "
                "FROM core.users u WHERE u.public_id = :u",
                {"c": code, "s": severity, "u": member.public_id},
            )

        class _Db:
            def transaction(self) -> object:
                return admin_session(db_urls)

        async def codes(severity: str | None) -> list[str]:
            page = (
                await list_fraud_signals(
                    SUPER,
                    _Db(),  # type: ignore[arg-type]
                    user_id=member.public_id,
                    severity=severity,
                    cursor=None,
                    limit=50,
                )
            ).data
            assert page is not None
            return [item.signal_code for item in page.items]

        assert await codes(None) == ["RECIPROCAL_TRADE"]
        assert await codes("LOW") == ["SESSION_NETWORK_CHANGED"]


async def test_a_medium_price_in_range_is_only_a_signal(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        await publish(db_urls, "fraud.risk", {**RISK, "price_min_sample": 5})
        for n in range(5):
            await listing_for_sale(
                env, await env.member(f"band{n}"), price=(1000 + 100 * n) * RUPEE
            )
        seller = await env.member("normalseller")
        listing = await _awaiting(env, seller, 1_150 * RUPEE)
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert (status, controls["FRAUD_RISK"]) == ("PUBLISHED", "PASSED")
        anomaly, _, classification, _ = await _assessment(db_urls, listing)
        assert anomaly == "LOW"
        assert classification in {"LOW", "MEDIUM"}


async def test_a_rapid_price_jump_on_resale(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller, buyer = await env.member("jumpseller"), await env.member("jumpbuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        licence = (await env.api.get("/v1/licenses", buyer)).json()["data"]["items"][0][
            "license_id"
        ]
        # Thresholds just above the purchase price, so the resale counts as a jump.
        await publish(
            db_urls,
            "fraud.risk",
            {**RISK, "jump_medium_bps": 10_001, "jump_high_bps": 10_002, "mediums_for_high": 3},
        )
        created = await env.api.create(
            buyer,
            {"listing_type": "RESALE", "source_license_id": licence, "price_paise": 2_200 * RUPEE},
        )
        assert created.status_code == 201, created.text
        listing = str(created.json()["data"]["listing_id"])
        assert (await env.api.publish(buyer, listing)).status_code == 200
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert (status, controls["FRAUD_RISK"]) == ("PUBLISHED", "PASSED")  # D-158
        _, jump, classification, _ = await _assessment(db_urls, listing)
        assert (jump, classification) == ("HIGH", "HIGH")
        signals = await execute(
            db_urls.migrator,
            "SELECT signal_code FROM core.fraud_signals WHERE listing_id = :l",
            {"l": await listing_uuid(db_urls, listing)},
        )
        assert ("RAPID_RELIST",) not in signals  # D-118: no rule on how soon anyone resells


async def test_no_category_price_limits_exist(db_urls: DbUrls) -> None:
    """Owner D-076 item 5: thresholds are statistical, never per-type prices."""
    rows = await execute(
        db_urls.migrator,
        "SELECT params FROM core.policy_versions WHERE policy_key = 'fraud.risk'",
    )
    keys = set(rows[0][0])
    assert not {
        key for key in keys if any(t in key.lower() for t in ("photo", "video", "max_price"))
    }


async def _signal_on_order(db_urls: DbUrls, order: str, seller: Account) -> None:
    """A HIGH blocking signal from one order, as the verification records it."""
    await owner_sql(
        db_urls,
        "INSERT INTO core.fraud_signals (id, order_id, user_id, signal_code, severity, blocking, "
        "score, detail) SELECT gen_random_uuid(), o.id, u.id, 'IDENTICAL_EVIDENCE', 'HIGH', true, "
        "80, '{}'::jsonb FROM core.orders o, core.users u WHERE o.public_id = :o "
        "AND u.public_id = :u",
        {"o": order, "u": seller.public_id},
    )


@pytest.mark.parametrize("verified_by", ["STAFF", "SYSTEM_MATCH"])
async def test_a_seller_signal_is_recorded_as_evidence_and_never_freezes_a_listing(
    db_urls: DbUrls, verified_by: str
) -> None:
    # Owner, D-121: once SUPER_ADMIN reviewed and verified an order, its signals no longer
    # count against the parties. Owner, D-158: a signal no one reviewed no longer freezes the
    # next listing either; the assessment keeps the evidence behind it for SUPER_ADMIN, and the
    # case page still explains a case the earlier rule opened.
    async with p6_env(db_urls) as env:
        await publish(db_urls, "fraud.risk", RISK)
        seller, buyer = await env.member("clearedseller"), await env.member("clearedbuyer")
        order, _ = await completed_purchase(env, buyer, seller, price=PRICE)
        await _signal_on_order(db_urls, order, seller)
        await owner_sql(
            db_urls,
            "UPDATE core.payments SET verified_by = :v, verified_by_staff_id = :s WHERE order_id = "
            "(SELECT id FROM core.orders WHERE public_id = :o)",
            {
                "v": verified_by,
                "s": "STF-SUPER0001" if verified_by == "STAFF" else None,
                "o": order,
            },
        )
        listing = await _awaiting(env, seller, PRICE)
        await _run(db_urls)
        status, controls = await _listing(db_urls, listing)
        assert (status, controls["FRAUD_RISK"]) == ("PUBLISHED", "PASSED")
        await _no_listing_cases(db_urls)
        if verified_by == "STAFF":
            assert (await _assessment(db_urls, listing))[2] == "LOW"
            return
        detail = await execute(
            db_urls.migrator,
            "SELECT a.classification, a.components FROM core.listing_risk_assessments a "
            "JOIN core.listings l ON l.id = a.listing_id WHERE l.public_id = :l",
            {"l": listing},
        )
        assert detail[0][0] == "HIGH"
        evidence = detail[0][1]["seller_signals"]
        assert {"code": "IDENTICAL_EVIDENCE", "severity": "HIGH", "order_id": order} == {
            k: evidence[0][k] for k in ("code", "severity", "order_id")
        }
        # A case the earlier rule opened (with this evidence) still shows on its page.
        listing_id = await listing_uuid(db_urls, listing)
        async with admin_session(db_urls) as session:
            await risk.open_case(
                session,
                subject_type="LISTING",
                subject_id=listing_id,
                reason_code="FRAUD_RISK_HIGH",
                risk_class="HIGH",
                blocking=False,
                detail=detail[0][1],
                actor=listing_checks.ACTOR,
            )
        # What SUPER_ADMIN sees on the case: the listing, the seller and the same evidence.
        from sqlalchemy import select  # noqa: PLC0415

        from strading.admin_api.routes.moderation import _risk_case  # noqa: PLC0415
        from strading.db.models.conduct import RiskReviewCase  # noqa: PLC0415

        async with admin_session(db_urls) as session:
            case = (
                await session.execute(
                    select(RiskReviewCase).where(RiskReviewCase.subject_type == "LISTING")
                )
            ).scalar_one()
            shown = await _risk_case(session, case)
        assert (shown.subject_id, shown.seller_id) == (listing, seller.public_id)
        assert shown.evidence[0]["order_id"] == order
        # The case page: the held listing with its price, and the order behind
        # the signal, with both parties.
        from strading.admin_api.routes.moderation import get_risk_review  # noqa: PLC0415

        class _Db:
            def transaction(self) -> object:
                return admin_session(db_urls)

        class _Request:  # no payment keys here: the masked values only
            class app:  # noqa: N801
                state = object()

        page = (await get_risk_review(case.public_id, _Request(), SUPER, _Db())).data  # type: ignore[arg-type]
        assert page is not None
        assert page.listing is not None
        assert page.product is not None
        assert (page.listing.listing_id, page.listing.price.amount_paise) == (listing, PRICE)
        assert page.seller is not None
        assert page.seller.user_id == seller.public_id
        [cited] = page.orders
        assert cited.order_id == order
        assert {cited.buyer.user_id, cited.seller.user_id} == {buyer.public_id, seller.public_id}
