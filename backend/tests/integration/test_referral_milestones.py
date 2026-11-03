"""Referral milestone rewards in My Tab (owner decision D-080 item 8; engineering D-081).

Three independent boxes: 4 completed direct referrals → ₹400, 12 → ₹1,200, 30 → ₹3,000
(owner D-124; D-080 had 50/80/150).
A referral counts only once that referred user has completed a purchase. Each box is claimed
exactly once, as a resale-capacity credit (never cash, never part of Total Reward), by a trusted
database function with a server-side count.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from typing import Any

import pytest

from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    execute,
    expect_sqlstate,
    set_user_status,
)
from tests.integration.listing_helpers import seed_product, user_id
from tests.integration.order_helpers import P6Env, owner_sql
from tests.integration.p9_helpers import (
    RecordingSender,
    notifications,
    one,
    p9_env,
    run_notifier,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
FORBID_MUTATION = "P0001"
MILESTONE_SOURCE = "REFERRAL_MILESTONE"

# Test fixture only: referred users, their referrals and their orders, written as the table owner
# with triggers off (as ``stub_order`` and ``seed_confirmed_commission`` do). The production
# paths are sign-up with a confirmed referral link and a verified purchase.
_SEED = """
WITH new_users AS (
    INSERT INTO core.users (id, public_id, username, phone_encrypted, phone_key_version,
        phone_lookup_hash, phone_hmac_key_version, phone_last4)
    SELECT gen_random_uuid(), ledger.random_public_id('USR'), :tag || g, '\\x00', 1,
        decode(md5(:tag || g), 'hex'), 1, '0000'
    FROM generate_series(1, :n) AS g
    RETURNING id
), referred AS (
    INSERT INTO core.referrals (id, referrer_user_id, referred_user_id, referral_code_id,
        sequence_no, attribution_source, confirmed_at)
    SELECT gen_random_uuid(), :referrer, new_users.id,
        (SELECT id FROM core.referral_codes WHERE user_id = :referrer),
        :base + row_number() OVER (), 'DEEP_LINK', now()
    FROM new_users
    RETURNING referred_user_id
)
INSERT INTO core.orders (id, public_id, buyer_user_id, seller_user_id, listing_id, product_id,
    product_version_id, listing_type, amount_paise, payment_route, status, hold_token,
    licence_type_code, licence_type_policy_version, reward_config_snapshot,
    reward_policy_version, purchase_reward_paise, seller_bonus_paise, order_policy_version,
    consent_policy_version, fee_policy_version, lock_expires_at)
SELECT gen_random_uuid(), ledger.random_public_id('ORD'), referred.referred_user_id, :seller,
    gen_random_uuid(), :product, :version, 'ORIGINAL', 10100, 'UPI', :status, gen_random_uuid(),
    'PERSONAL_RESALE', 1, '{}'::jsonb, 1, 0, 0, 1, 1, 1, now() + interval '1 hour'
FROM referred
"""


class Referrals:
    """Adds direct referrals to one referrer, with a purchase in a given state."""

    def __init__(self, env: P6Env, referrer: uuid.UUID, seller: uuid.UUID, product: Any) -> None:
        self.env, self.referrer, self.seller, self.product = env, referrer, seller, product
        self.recorded = 0

    async def add(self, n: int, *, order_status: str = "COMPLETED") -> None:
        await owner_sql(
            self.env.db_urls,
            _SEED,
            {
                "tag": f"m{secrets.token_hex(3)}_",
                "n": n,
                "referrer": self.referrer,
                "base": self.recorded,
                "seller": self.seller,
                "product": self.product.product_id,
                "version": self.product.version_id,
                "status": order_status,
            },
        )
        self.recorded += n


async def _setup(env: P6Env) -> tuple[Any, Referrals]:
    referrer = await env.member("milestoner")
    seller = await env.member("milestoneseller")
    referrer_id = await user_id(env.db_urls, referrer.public_id)
    seller_id = await user_id(env.db_urls, seller.public_id)
    await owner_sql(
        env.db_urls,
        "INSERT INTO core.referral_codes (id, user_id, code, referrals_recorded) "
        "VALUES (gen_random_uuid(), :u, ledger.random_public_id('REF'), 0) "
        "ON CONFLICT (user_id) DO NOTHING",
        {"u": referrer_id},
    )
    product = await seed_product(env.db_urls, seller_id)
    return referrer, Referrals(env, referrer_id, seller_id, product)


async def _boxes(env: P6Env, account: Any) -> dict[str, Any]:
    data: dict[str, Any] = (await env.api.get("/v1/referral/milestones", account)).json()["data"]
    return data


async def _credits(db_urls: DbUrls, referrer: uuid.UUID) -> list[int]:
    rows = await execute(
        db_urls.migrator,
        "SELECT amount_paise FROM ledger.resale_capacity_adjustments "
        "WHERE user_id = :u AND source_type = :s ORDER BY created_at",
        {"u": referrer, "s": MILESTONE_SOURCE},
    )
    return [row[0] for row in rows]


async def test_boxes_open_at_completed_referrals_and_are_claimed_once(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        referrer, referrals = await _setup(env)
        await referrals.add(3)
        await referrals.add(3, order_status="REJECTED")  # no completed purchase: never counts
        boxes = await _boxes(env, referrer)
        assert boxes["completed_referrals"] == 3
        assert [(b["code"], b["required_referrals"], b["status"]) for b in boxes["milestones"]] == [
            ("A", 4, "LOCKED"),
            ("B", 12, "LOCKED"),
            ("C", 30, "LOCKED"),
        ]
        assert [b["reward"]["amount_paise"] for b in boxes["milestones"]] == [
            40_000,
            120_000,
            300_000,
        ]
        assert "not cash" in boxes["note"]
        early = await env.api.post("/v1/referral/milestones/A/claim", referrer)
        assert early.status_code == 409
        assert await _credits(db_urls, referrals.referrer) == []

        await referrals.add(1)  # the 4th completed direct referral
        boxes = await _boxes(env, referrer)
        assert [b["status"] for b in boxes["milestones"]] == ["CLAIMABLE", "LOCKED", "LOCKED"]
        claimed = await env.api.post("/v1/referral/milestones/A/claim", referrer)
        assert claimed.status_code == 201, claimed.text
        assert claimed.json()["data"]["reward"]["amount_paise"] == 40_000
        again = await env.api.post("/v1/referral/milestones/A/claim", referrer)
        assert again.status_code == 409  # exactly once
        assert await _credits(db_urls, referrals.referrer) == [40_000]
        assert (await _boxes(env, referrer))["milestones"][0]["status"] == "CLAIMED"
        audit = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'referral.milestone_claimed'",
        )
        assert audit == 1
        # A capacity credit only: Total Reward does not change.
        summary = (await env.api.get("/v1/rewards/summary", referrer)).json()["data"]
        assert summary["total"]["total_reward"]["amount_paise"] == 0
        # Announced in the Message Box, never pushed.
        await run_notifier(db_urls, RecordingSender())
        rows = [
            r
            for r in await notifications(db_urls, referrer)
            if r["template"] == "MILESTONE_CLAIMED"
        ]
        assert [r["push"] for r in rows] == [False]


async def test_concurrent_claims_of_one_box_credit_once(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        referrer, referrals = await _setup(env)
        await referrals.add(12)
        results = await asyncio.gather(
            *(env.api.post("/v1/referral/milestones/B/claim", referrer) for _ in range(5))
        )
        assert sorted(r.status_code for r in results) == [201, 409, 409, 409, 409]
        assert await _credits(db_urls, referrals.referrer) == [120_000]


async def test_a_restricted_account_claims_only_after_restoration(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        referrer, referrals = await _setup(env)
        await referrals.add(30)
        await set_user_status(db_urls.migrator, "FROZEN", user_id=referrals.referrer)
        frozen = await env.api.post("/v1/referral/milestones/C/claim", referrer)
        assert frozen.status_code == 403
        assert await _credits(db_urls, referrals.referrer) == []
        await set_user_status(db_urls.migrator, "ACTIVE", user_id=referrals.referrer)
        for code in ("A", "B", "C"):
            response = await env.api.post(f"/v1/referral/milestones/{code}/claim", referrer)
            assert response.status_code == 201, response.text
        written = await _credits(db_urls, referrals.referrer)
        assert sum(written) == 460_000  # ₹4,600 in all, at most
        unknown = await env.api.post("/v1/referral/milestones/D/claim", referrer)
        assert unknown.status_code == 404


async def test_the_database_guards_milestone_claims(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        referrer, referrals = await _setup(env)
        await referrals.add(4)
        assert (await env.api.post("/v1/referral/milestones/A/claim", referrer)).status_code == 201
        claim = await one(db_urls, "SELECT id FROM ledger.referral_milestone_claims")
        # The consumer role never writes claims or capacity itself; only the function does.
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO ledger.referral_milestone_claims (id, public_id, user_id, "
            "milestone_code, completed_referrals, amount_paise, actor) VALUES "
            f"(gen_random_uuid(), 'RMC-7F42K91QXM3A', '{referrals.referrer}', 'B', 12, 120000, "
            "'x')",
            PERMISSION_DENIED,
        )
        # A claim below its threshold, or for another amount, is refused for every role.
        await expect_sqlstate(
            db_urls.migrator,
            "INSERT INTO ledger.referral_milestone_claims (id, public_id, user_id, "
            "milestone_code, completed_referrals, amount_paise, actor) VALUES "
            f"(gen_random_uuid(), 'RMC-7F42K91QXM3B', '{referrals.referrer}', 'B', 11, 120000, "
            "'x')",
            CHECK_VIOLATION,
        )
        # No milestone credit exists without its claim, and claims never change.
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
            "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) VALUES "
            f"(gen_random_uuid(), 'ADJ-7F42K91QXM3A', '{referrals.referrer}', 40000, 'DELTA', "
            f"'probe', 'SYSTEM', '{MILESTONE_SOURCE}', gen_random_uuid())",
            CHECK_VIOLATION,
        )
        await expect_sqlstate(
            db_urls.migrator,
            f"UPDATE ledger.referral_milestone_claims SET amount_paise = 1 WHERE id = '{claim}'",
            FORBID_MUTATION,
        )
        await expect_sqlstate(
            db_urls.migrator,
            "UPDATE core.referral_milestones SET amount_paise = 1",
            FORBID_MUTATION,
        )
