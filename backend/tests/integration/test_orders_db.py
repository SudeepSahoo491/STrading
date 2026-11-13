"""Database guards for P6 (migration 0008): triggers and grants hold for every role, whatever
the application does (defence in depth behind the use cases)."""

from __future__ import annotations

import secrets

import pytest

from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    execute,
    expect_sqlstate,
)
from tests.integration.order_helpers import (
    RUPEE,
    create_order,
    listing_for_sale,
    order_row,
    p6_env,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
INSUFFICIENT_PRIVILEGE = "42501"
PRICE = 2129 * RUPEE


async def _order(db_urls: DbUrls) -> dict[str, object]:
    async with p6_env(db_urls) as env:
        seller = await env.member(f"s{secrets.token_hex(3)}")
        buyer = await env.member(f"b{secrets.token_hex(3)}")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        row = await order_row(env, order_id)
        return {"public": order_id, **row}


async def test_the_consumer_api_cannot_move_an_order_forward(db_urls: DbUrls) -> None:
    order = await _order(db_urls)
    where = f"WHERE id = '{order['id']}'"
    for status in ("AWAITING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW", "COMPLETED", "FROZEN"):
        await expect_sqlstate(
            db_urls.app,
            f"UPDATE core.orders SET status = '{status}' {where}",
            INSUFFICIENT_PRIVILEGE,
        )
    await expect_sqlstate(
        db_urls.app,
        f"UPDATE core.orders SET buyer_evidence_status = 'ACCEPTED' {where}",
        INSUFFICIENT_PRIVILEGE,
    )
    # Column grants: the consumer API cannot touch acceptance times or the clock at all.
    await expect_sqlstate(
        db_urls.app,
        f"UPDATE core.orders SET seller_evidence_clock_started_at = now() {where}",
        PERMISSION_DENIED,
    )
    # Order facts never change, for any role (the table owner included).
    for column, value in (("amount_paise", "1"), ("payment_route", "'BANK'")):
        await expect_sqlstate(
            db_urls.migrator, f"UPDATE core.orders SET {column} = {value} {where}", CHECK_VIOLATION
        )


async def test_completed_needs_the_verified_payment_record(db_urls: DbUrls) -> None:
    order = await _order(db_urls)
    where = f"WHERE id = '{order['id']}'"
    # Even the admin role and the owner cannot skip the state machine or the payment row.
    await expect_sqlstate(
        db_urls.admin, f"UPDATE core.orders SET status = 'COMPLETED' {where}", CHECK_VIOLATION
    )
    await expect_sqlstate(
        db_urls.admin,
        f"UPDATE core.orders SET status = 'AWAITING_SELLER_EVIDENCE' {where}",
        CHECK_VIOLATION,  # the buyer evidence must be accepted first
    )
    await expect_sqlstate(
        db_urls.migrator,
        "INSERT INTO core.orders (id, public_id, buyer_user_id, seller_user_id, listing_id, "
        "product_id, product_version_id, listing_type, amount_paise, payment_route, status, "
        "hold_token, licence_type_code, licence_type_policy_version, reward_config_snapshot, "
        "reward_policy_version, purchase_reward_paise, seller_bonus_paise, order_policy_version, "
        "fee_policy_version, lock_expires_at) SELECT gen_random_uuid(), 'ORD-ZZZZZZZZZZZZ', "
        "buyer_user_id, seller_user_id, listing_id, product_id, product_version_id, 'ORIGINAL', 1, "
        "'UPI', 'COMPLETED', gen_random_uuid(), 'X', 1, '{}', 1, 0, 0, 1, 1, now() + interval '1h' "
        f"FROM core.orders {where}",
        CHECK_VIOLATION,  # an order starts as AWAITING_BUYER_EVIDENCE
    )


async def test_instructions_and_history_are_append_only(db_urls: DbUrls) -> None:
    order = await _order(db_urls)
    for table in (
        "core.manual_payment_instructions",
        "core.order_status_history",
        "ledger.settlement_events",
    ):
        await expect_sqlstate(
            db_urls.migrator, f"UPDATE {table} SET created_at = now()", RAISE_EXCEPTION
        )
        await expect_sqlstate(db_urls.migrator, f"DELETE FROM {table}", RAISE_EXCEPTION)
        await expect_sqlstate(db_urls.app, f"DELETE FROM {table}", PERMISSION_DENIED)
    assert order


async def test_settlement_amounts_never_change_and_frozen_stays_frozen(db_urls: DbUrls) -> None:
    order = await _order(db_urls)
    where = f"WHERE order_id = '{order['id']}'"
    await expect_sqlstate(
        db_urls.migrator,
        "UPDATE ledger.settlements SET gross_entitlement_paise = 1, "
        f"net_entitlement_paise = 1 {where}",
        CHECK_VIOLATION,
    )
    await expect_sqlstate(
        db_urls.app,
        f"UPDATE ledger.settlements SET status = 'COMPLETED' {where}",
        INSUFFICIENT_PRIVILEGE,
    )
    await execute(db_urls.admin, f"UPDATE ledger.settlements SET status = 'FROZEN' {where}")
    for back in ("PENDING_BUYER_EVIDENCE", "PENDING_SELLER_EVIDENCE", "VERIFYING", "UNDER_REVIEW"):
        await expect_sqlstate(
            db_urls.admin,
            f"UPDATE ledger.settlements SET status = '{back}' {where}",
            CHECK_VIOLATION,
        )
    await expect_sqlstate(
        db_urls.admin,
        f"UPDATE ledger.settlements SET status = 'COMPLETED' {where}",
        CHECK_VIOLATION,
    )


async def test_destination_guards(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("guardsel")
        await env.api.destination(seller, {"type": "UPI", "upi_vpa": "guard.one@okaxis"})
    rows = await execute(db_urls.migrator, "SELECT id FROM core.payout_destinations")
    where = f"WHERE id = '{rows[0][0]}'"
    await expect_sqlstate(
        db_urls.app,
        f"UPDATE core.payout_destinations SET upi_vpa_masked = 'x' {where}",
        PERMISSION_DENIED,
    )
    await expect_sqlstate(
        db_urls.migrator,
        f"UPDATE core.payout_destinations SET upi_vpa_masked = 'x' {where}",
        CHECK_VIOLATION,  # payment details never change
    )
    await execute(db_urls.app, f"UPDATE core.payout_destinations SET status = 'REMOVED' {where}")
    await expect_sqlstate(
        db_urls.app,
        f"UPDATE core.payout_destinations SET status = 'ACTIVE' {where}",
        CHECK_VIOLATION,  # removed stays removed
    )


async def test_the_media_role_writes_evidence_results_only(db_urls: DbUrls) -> None:
    order = await _order(db_urls)
    for statement in (
        "SELECT * FROM core.orders",
        "SELECT upi_vpa_encrypted FROM core.payout_destinations",
        "SELECT * FROM core.manual_payment_instructions",
        "SELECT utr_normalized FROM core.payment_evidence_submissions",
        "SELECT * FROM core.evidence_files",
        "SELECT * FROM ledger.settlements",
        f"UPDATE core.orders SET status = 'VERIFYING' WHERE id = '{order['id']}'",
        "INSERT INTO core.payments (id) VALUES (gen_random_uuid())",
    ):
        await expect_sqlstate(db_urls.media, statement, PERMISSION_DENIED)


async def test_reporting_never_reads_payment_secrets_or_signal_details(db_urls: DbUrls) -> None:
    await _order(db_urls)
    await execute(db_urls.readonly, "SELECT id, upi_vpa_masked FROM core.payout_destinations")
    for statement in (
        "SELECT account_number_encrypted FROM core.payout_destinations",
        "SELECT upi_vpa_encrypted FROM core.manual_payment_instructions",
        "SELECT destination_hash FROM core.payout_destinations",
        "SELECT payee_text FROM core.evidence_ocr_results",
        "SELECT scan_detail FROM core.evidence_files",
        "SELECT detail FROM core.fraud_signals",
    ):
        await expect_sqlstate(db_urls.readonly, statement, PERMISSION_DENIED)
    # The consumer API never reads fraud signals, OCR or integrity results, or review details.
    for statement in (
        "SELECT * FROM core.fraud_signals",
        "SELECT * FROM core.evidence_ocr_results",
        "SELECT * FROM core.evidence_integrity_results",
        "SELECT checks FROM core.transaction_verification_records",
        "SELECT reasons FROM core.payment_review_cases",
        "SELECT * FROM core.admin_intervention_cases",
    ):
        await expect_sqlstate(db_urls.app, statement, PERMISSION_DENIED)


async def test_evidence_submissions_never_change_their_typed_fields(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("typedsel")
        buyer = await env.member("typedbuy")
        listing = await listing_for_sale(env, seller)
        order_id = str((await create_order(env, buyer, listing))["order_id"])
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE)
    # The admin role has no grant on typed fields, and even the owner is stopped by the trigger.
    await expect_sqlstate(
        db_urls.admin,
        "UPDATE core.payment_evidence_submissions SET amount_claimed_paise = 1",
        PERMISSION_DENIED,
    )
    await expect_sqlstate(
        db_urls.migrator,
        "UPDATE core.payment_evidence_submissions SET amount_claimed_paise = 1",
        CHECK_VIOLATION,
    )
    await expect_sqlstate(
        db_urls.app,
        "UPDATE core.payment_evidence_submissions SET status = 'ACCEPTED'",
        PERMISSION_DENIED,
    )
    await expect_sqlstate(
        db_urls.admin,
        "UPDATE core.payment_evidence_submissions SET status = 'SUBMITTED'",
        CHECK_VIOLATION,  # ACCEPTED can only become SUPERSEDED
    )


async def test_the_five_destination_limit_holds_in_the_database(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        seller = await env.member("limitsel")
        for n in range(5):
            response = await env.api.destination(
                seller, {"type": "UPI", "upi_vpa": f"lim{n}@okaxis"}
            )
            assert response.status_code == 201
    await expect_sqlstate(
        db_urls.migrator,
        "INSERT INTO core.payout_destinations (id, public_id, seller_user_id, type, "
        "upi_vpa_encrypted, upi_vpa_masked, data_key_version) SELECT gen_random_uuid(), "
        "'DST-ZZZZZZZZZZZZ', seller_user_id, 'UPI', '\\x00', 'z***@x', 1 FROM "
        "core.payout_destinations LIMIT 1",
        CHECK_VIOLATION,
    )
