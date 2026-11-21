"""Helpers for the P7 integration tests (referrals, commissions, promotion, Owned Things).

**Test fixtures, never production paths:** ``seed_confirmed_commission`` writes a referral and a
confirmed commission as the table owner with triggers off (``session_replication_role =
replica``), so tests of the capacity interface can reference a real, confirmed commission
without running a whole purchase. The production path is finalization plus the order-jobs
worker, which ``test_referrals_*`` exercise end to end.
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

import httpx2

from strading.core.ids import new_public_id, uuid7
from tests.integration.auth_helpers import INTEGRITY, Account, bearer, client_info, emulator_token
from tests.integration.conftest import DbUrls
from tests.integration.listing_helpers import seed_product, stub_order
from tests.integration.order_helpers import (
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    owner_sql,
    seed_user,
    submit_evidence,
)
from tests.integration.product_helpers import CONSENT_POLICY


async def seed_confirmed_commission(
    db_urls: DbUrls, referrer_id: uuid.UUID, amount_paise: int, *, status: str = "CONFIRMED"
) -> tuple[uuid.UUID, uuid.UUID]:
    """A referral, a completed order and a commission of ``amount_paise`` with its events up to
    ``status``. Returns ``(commission_id, order_id)``."""
    referred = await seed_user(db_urls, f"rf{secrets.token_hex(4)}")
    product = await seed_product(db_urls, referrer_id)
    gross = amount_paise * 200  # 0.5 %
    order_id = await stub_order(
        db_urls, buyer=referred, seller=referrer_id, product=product, amount_paise=gross
    )
    code_id, referral_id, commission_id = uuid7(), uuid7(), uuid7()
    statements: list[tuple[str, dict[str, Any]]] = [
        (
            "INSERT INTO core.referral_codes (id, user_id, code, referrals_recorded) "
            "VALUES (:id, :u, :code, 1) ON CONFLICT (user_id) DO NOTHING",
            {"id": code_id, "u": referrer_id, "code": new_public_id("REF")},
        ),
        (
            "INSERT INTO core.referrals (id, referrer_user_id, referred_user_id, "
            "referral_code_id, sequence_no, attribution_source, confirmed_at) SELECT :id, :r, "
            ":d, id, 1000 + floor(random() * 100000)::int, 'DEEP_LINK', now() "
            "FROM core.referral_codes WHERE user_id = :r",
            {"id": referral_id, "r": referrer_id, "d": referred},
        ),
        (
            "INSERT INTO ledger.referral_commissions (id, public_id, referral_id, "
            "referrer_user_id, referred_user_id, source_order_id, gross_transaction_value_paise, "
            "commission_rate_bps, commission_amount_paise, commission_policy_version, "
            "confirm_after) VALUES (:id, :pid, :ref, :r, :d, :o, :gross, 50, :amount, 1, now())",
            {
                "id": commission_id,
                "pid": new_public_id("COM"),
                "ref": referral_id,
                "r": referrer_id,
                "d": referred,
                "o": order_id,
                "gross": gross,
                "amount": amount_paise,
            },
        ),
    ]
    steps = {"PENDING": ["PENDING"], "CONFIRMED": ["PENDING", "CONFIRMED"]}[status]
    statements += [
        (
            "INSERT INTO ledger.referral_commission_events (id, commission_id, to_status, reason, "
            "actor) VALUES (:id, :c, :s, 'fixture', 'test')",
            {"id": uuid7(), "c": commission_id, "s": step},
        )
        for step in steps
    ]
    for sql, params in statements:
        await owner_sql(db_urls, sql, params)
    return commission_id, order_id


class ReferralApi:
    """The public sign-up calls with a referral (D-069)."""

    def __init__(self, client: httpx2.AsyncClient) -> None:
        self.client = client

    async def ticket(self, phone: str) -> str:
        started = await self.client.post("/v1/auth/start", json={"phone": phone}, headers=INTEGRITY)
        nonce = started.json()["data"]["nonce"]
        verified = await self.client.post(
            "/v1/auth/verify",
            json={
                "firebase_id_token": emulator_token(phone),
                "nonce": nonce,
                "client": client_info(),
            },
            headers=INTEGRITY,
        )
        assert verified.status_code == 200, verified.text
        return str(verified.json()["data"]["signup_ticket"])

    async def preview(self, ticket: str, code: str) -> httpx2.Response:
        return await self.client.post(
            "/v1/auth/referral-preview",
            json={"signup_ticket": ticket, "referral_code": code},
            headers=INTEGRITY,
        )

    async def register(
        self, ticket: str, username: str, confirmation: str | None = None
    ) -> httpx2.Response:
        body: dict[str, Any] = {
            "signup_ticket": ticket,
            "username": username,
            "client": client_info(),
        }
        if confirmation is not None:
            body["referral_confirmation"] = confirmation
        return await self.client.post("/v1/auth/register", json=body, headers=INTEGRITY)

    async def code(self, account: Account) -> str:
        response = await self.client.get("/v1/referral/code", headers=bearer(account.access_token))
        assert response.status_code == 200, response.text
        return str(response.json()["data"]["code"])


def referral_api(env: P6Env) -> ReferralApi:
    return ReferralApi(env.api.auth.client)


async def accept_terms(env: P6Env, account: Account) -> None:
    for document, version in CONSENT_POLICY["documents"].items():
        response = await env.api.client.post(
            "/v1/consents",
            json={"document_type": document, "version": version},
            headers=bearer(account.access_token),
        )
        assert response.status_code == 200, response.text


async def referred_member(env: P6Env, referrer: Account, name: str) -> Account:
    """Sign up through the referrer's App Link (preview, then *Confirm*), accept the terms."""
    api = referral_api(env)
    phone = env.next_phone()
    ticket = await api.ticket(phone)
    preview = await api.preview(ticket, await api.code(referrer))
    assert preview.status_code == 200, preview.text
    registered = await api.register(ticket, name, preview.json()["data"]["referral_confirmation"])
    assert registered.status_code == 201, registered.text
    data = registered.json()["data"]
    account = Account(
        phone=phone,
        username=name,
        public_id=data["user"]["public_id"],
        access_token=data["tokens"]["access_token"],
        refresh_token=data["tokens"]["refresh_token"],
        installation=uuid.uuid4(),
    )
    await accept_terms(env, account)
    return account


async def completed_purchase(
    env: P6Env,
    seller: Account,
    buyer: Account,
    *,
    price: int,
    utr: str | None = None,
    licence_type: str = "PERSONAL_RESALE",
) -> tuple[str, uuid.UUID]:
    """A published listing, an order and both parties' matching evidence → ``COMPLETED``."""
    utr = utr or f"4{secrets.randbelow(10**11):011d}"
    listing = await listing_for_sale(env, seller, price=price, licence_type=licence_type)
    order_id = str((await create_order(env, buyer, listing))["order_id"])
    await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=price, utr=utr)
    await submit_evidence(env, seller, order_id, "SELLER", amount_paise=price, utr=utr)
    row = await order_row(env, order_id)
    assert row["status"] == "COMPLETED", row
    return order_id, row["id"]
