"""Licences, licence certificates and reward display (PDF §6, §30, §31; owner decisions D-072,
C-014, D-070).

* The certificate is a server-generated PDF with the owner-approved fields, behind an
  authenticated, short-lived, session-bound grant; no permanent or public URL; its status is
  current on every view; each view is audited with the document hash.
* "Total Reward Earned Today" and "Total Reward" are purchase rewards plus confirmed referral
  commission, both shown and labelled as rewards; the ₹5 and the promotional bonus are their
  own lines; the balance history keeps §31's categories apart.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from tests.integration.auth_helpers import bearer
from tests.integration.conftest import DbUrls
from tests.integration.order_helpers import RUPEE, owner_sql, p6_env, run_jobs, scalar
from tests.integration.referral_helpers import completed_purchase, referred_member

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE  # reward ₹2,129 × 6.2 % + ₹5 = ₹136.99 (D-053); commission ₹10.64
FORBIDDEN = ("wallet", "cash earned", "withdrawable balance", "investment return", "interest")


async def test_resale_eligibility_follows_the_listing_gate(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("gateseller")
        buyer = await env.member("gatebuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        client, headers = env.api.client, bearer(buyer.access_token)
        [licence] = (await client.get("/v1/licenses", headers=headers)).json()["data"]["items"]
        assert licence["resale_eligible"] is True
        assert licence["active_listing_id"] is None
        licence_id = licence["license_id"]
        [row] = (await client.get("/v1/orders", headers=headers)).json()["data"]["items"]
        assert (row["license_id"], row["resale_eligible"]) == (licence_id, True)
        assert row["licence_type_code"] == licence["licence_type_code"]
        sold = await client.get("/v1/orders", headers=bearer(seller.access_token))
        assert sold.json()["data"]["items"][0]["license_id"] is None

        created = await env.api.create(
            buyer,
            {"listing_type": "RESALE", "source_license_id": licence_id, "price_paise": PRICE},
        )
        assert created.status_code == 201, created.text
        listing = created.json()["data"]["listing_id"]
        detail = (await client.get(f"/v1/licenses/{licence_id}", headers=headers)).json()["data"]
        assert (detail["resale_eligible"], detail["active_listing_id"]) == (False, listing)

        # A frozen product closes the gate, and the licence says so before any listing is tried.
        cancelled = await env.api.call("POST", f"/v1/listings/{listing}/cancel", buyer, key=True)
        assert cancelled.status_code == 200, cancelled.text
        await owner_sql(
            db_urls,
            "UPDATE core.products SET status = 'FROZEN' WHERE public_id = :id",
            {"id": licence["product_id"]},
        )
        detail = (await client.get(f"/v1/licenses/{licence_id}", headers=headers)).json()["data"]
        assert (detail["resale_eligible"], detail["active_listing_id"]) == (False, None)
        refused = await env.api.create(
            buyer,
            {"listing_type": "RESALE", "source_license_id": licence_id, "price_paise": PRICE},
        )
        assert refused.status_code == 403
        assert refused.json()["error"]["code"] == "RESALE_NOT_PERMITTED"


async def test_licences_and_the_certificate(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("certseller")
        buyer = await env.member("certbuyer")
        await completed_purchase(env, seller, buyer, price=PRICE)
        client, headers = env.api.client, bearer(buyer.access_token)
        [licence] = (await client.get("/v1/licenses", headers=headers)).json()["data"]["items"]
        assert licence["status"] == "ACTIVE"
        assert licence["licence_version"] == 1
        assert licence["platform_terms_version"] == "t-1"  # the order's TERMS version (D-067)
        assert len(licence["licence_hash"]) == 64
        licence_id = licence["license_id"]
        # Only the holder sees it (the seller granted it but does not hold it).
        assert (
            await client.get(f"/v1/licenses/{licence_id}", headers=bearer(seller.access_token))
        ).status_code == 404

        grant = await client.get(f"/v1/licenses/{licence_id}/certificate", headers=headers)
        assert grant.status_code == 200, grant.text
        url = grant.json()["data"]["certificate_url"]
        assert url.startswith("/v1/certificate-grants/CRT-")
        assert "http" not in url  # an API path that still needs the bearer token
        document = await client.get(url, headers=headers)
        assert document.status_code == 200
        assert document.headers["content-type"] == "application/pdf"
        assert document.headers["cache-control"] == "no-store, private"
        pdf = document.content
        assert pdf.startswith(b"%PDF-1.4")
        for value in (
            licence_id,
            licence["product_id"],
            licence["product_version_id"],
            "PERSONAL_RESALE",
            "ce***r",  # masked owner identity
            "ACTIVE",
            licence["product_file_hash"],
            "t-1",
            licence["licence_hash"],
        ):
            assert value.encode() in pdf, value
        assert b"certbuyer" not in pdf
        assert buyer.phone.encode() not in pdf
        audited = await scalar(
            env,
            "SELECT after_snapshot->>'document_sha256' FROM audit.audit_logs "
            "WHERE action = 'licence.certificate_viewed'",
        )
        assert audited == hashlib.sha256(pdf).hexdigest()

        # Bound to the holder and the backend session; short-lived.
        assert (await client.get(url, headers=bearer(seller.access_token))).status_code == 404
        assert (await client.get(url)).status_code == 401
        assert (
            await client.get(
                f"/v1/licenses/{licence_id}/certificate", headers=bearer(seller.access_token)
            )
        ).status_code == 404
        # The printed status is the current one.
        await owner_sql(
            db_urls,
            "UPDATE core.licenses SET status = 'REVOKED' WHERE public_id = :p",
            {"p": licence_id},
        )
        assert b"REVOKED" in (await client.get(url, headers=headers)).content
        await owner_sql(
            db_urls,
            "UPDATE core.certificate_access_grants SET created_at = now() - interval '1 hour', "
            "expires_at = now() - interval '30 minutes'",
        )
        expired = await client.get(url, headers=headers)
        assert expired.status_code == 403
        assert expired.json()["error"]["code"] == "ACCESS_GRANT_EXPIRED"
        # Another backend session of the same user cannot use the grant; signing in again
        # also replaces the old session (one active session per account, D-076).
        other = await env.api.auth.sign_in(buyer.phone)
        assert (
            await client.get(url, headers=bearer(other["tokens"]["access_token"]))
        ).status_code == 404
        assert (await client.get(url, headers=headers)).status_code == 401


async def test_reward_totals_history_and_balance_history(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        referrer = await env.member("rewardref")
        buyer = await referred_member(env, referrer, "rewardbuyer")
        seller = await env.member("rewardseller")
        # The commission is credited when the purchase completes (owner D-080 item 5).
        order_id, _ = await completed_purchase(env, seller, buyer, price=PRICE)
        await run_jobs(db_urls)
        client = env.api.client
        # The bonus appears in the histories once its owner claimed it (owner D-124).
        for account in (buyer, seller):
            claim = await env.api.post("/v1/promotions/bonus/claim", account)
            assert claim.status_code == 201, claim.text

        buyer_summary = (
            await client.get("/v1/rewards/summary", headers=bearer(buyer.access_token))
        ).json()["data"]
        reward = {"amount_paise": 13_699, "display": "₹136.99"}
        zero = {"amount_paise": 0, "display": "₹0"}
        for period in ("today", "total"):
            assert buyer_summary[period] == {
                "purchase_rewards": reward,
                "confirmed_referral_commission": zero,
                "total_reward": reward,  # the promotional bonus is never part of it (D-072)
            }
        assert "not cash" in buyer_summary["label"]
        referrer_summary = (
            await client.get("/v1/rewards/summary", headers=bearer(referrer.access_token))
        ).json()["data"]
        commission = {"amount_paise": 1_064, "display": "₹10.64"}
        assert referrer_summary["total"] == {
            "purchase_rewards": zero,
            "confirmed_referral_commission": commission,
            "total_reward": commission,
        }

        history = (
            await client.get("/v1/rewards/history", headers=bearer(buyer.access_token))
        ).json()["data"]
        assert [(i["entry_type"], i["amount"]["amount_paise"]) for i in history["items"]] == [
            ("PURCHASE_REWARD", 13_699)
        ]
        bonus = history["promotional_bonus"]
        assert bonus["state"] == "USABLE"
        assert 80_000 <= bonus["amount"]["amount_paise"] <= 99_900
        assert bonus["description"] == "Welcome bonus"  # owner change request #17

        seller_balance = (
            await client.get("/v1/balance-history", headers=bearer(seller.access_token))
        ).json()["data"]["items"]
        by_category = {(i["category"], i["transaction_id"][:3]) for i in seller_balance}
        assert ("SELL", "ORD") in by_category
        assert ("REWARD", "RWD") in by_category  # the ₹5, as its own reward line
        assert ("REWARD", "PRM") in by_category  # the seller's own promotional bonus
        buyer_buys = (
            await client.get("/v1/balance-history?filter=BUY", headers=bearer(buyer.access_token))
        ).json()["data"]["items"]
        assert [(i["transaction_id"], i["amount"]["amount_paise"]) for i in buyer_buys] == [
            (order_id, PRICE)
        ]
        assert buyer_buys[0]["description"].startswith("Purchased ")
        referrer_commissions = (
            await client.get(
                "/v1/balance-history?filter=COMMISSION", headers=bearer(referrer.access_token)
            )
        ).json()["data"]["items"]
        assert [(i["status"], i["amount"]["amount_paise"]) for i in referrer_commissions] == [
            ("CONFIRMED", 1_064)
        ]
        everything = json.dumps(
            [buyer_summary, referrer_summary, history, seller_balance, referrer_commissions]
        ).lower()
        for word in FORBIDDEN:
            assert word not in everything, word
        bad = await client.get(
            "/v1/balance-history?filter=WALLET", headers=bearer(buyer.access_token)
        )
        assert bad.status_code == 422
