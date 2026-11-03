"""The first-1000 promotional bonus (owner decisions D-070, D-073, D-075, D-076; D-074).

A slot is taken only by a new account that passed OTP, completed registration and accepted
its last mandatory terms document, **in that same transaction** (owner correction: no worker,
no delay): the trusted database function grants it atomically with a random ₹800–₹999 amount
(owner D-124; D-070 had ₹300–₹500). Since D-124 the capacity credit waits for the user's claim
(``POST /v1/promotions/bonus/claim``), which writes it exactly once. At most 10,000 grants
(D-124; the public name stays "first 1000"), one per user, the counter never below zero, a
failed transaction consumes nothing. The account status is not
an eligibility condition (D-075): a restriction locks the bonus (at grant time too) and an
unblock restores it. There is no permanent restriction, so a bonus is never revoked (D-076);
the grant row never changes and every step is audited.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from strading.audit.writer import Actor
from strading.listings import capacity
from strading.promotions import first_1000
from tests.integration.auth_helpers import Account, bearer
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    execute,
    expect_sqlstate,
    set_user_status,
)
from tests.integration.listing_helpers import user_id
from tests.integration.order_helpers import P6Env, owner_sql, p6_env, scalar
from tests.integration.p9_helpers import RecordingSender, notifications, run_notifier
from tests.integration.product_helpers import CONSENT_POLICY, publish

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
ACTOR = Actor.system("test")
STAFF = Actor("ADMIN", "staff:test")


async def _campaign(env: P6Env) -> tuple[int, str]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT remaining_slots, status FROM core.promotion_campaigns WHERE code = 'FIRST_1000'",
    )
    return rows[0][0], rows[0][1]


async def _grants(env: P6Env, account: Account | None = None) -> list[tuple[Any, ...]]:
    sql = (
        "SELECT g.slot_no, g.amount_paise, u.public_id FROM ledger.promotion_grants g "
        "JOIN core.users u ON u.id = g.user_id"
    )
    params: dict[str, Any] = {}
    if account is not None:
        sql += " WHERE u.public_id = :p"
        params["p"] = account.public_id
    return [
        tuple(r) for r in await execute(env.db_urls.migrator, sql + " ORDER BY g.slot_no", params)
    ]


async def _promo_entries(env: P6Env, account: Account) -> list[tuple[str, int]]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT a.source_type, a.amount_paise FROM ledger.resale_capacity_adjustments a "
        "JOIN core.users u ON u.id = a.user_id WHERE u.public_id = :p "
        "AND a.source_type LIKE 'PROMOTIONAL_BONUS%' ORDER BY a.created_at, a.id",
        {"p": account.public_id},
    )
    return [(r[0], r[1]) for r in rows]


async def _events(env: P6Env, account: Account) -> list[str]:
    rows = await execute(
        env.db_urls.migrator,
        "SELECT e.event_type FROM ledger.promotion_grant_events e "
        "JOIN ledger.promotion_grants g ON g.id = e.grant_id JOIN core.users u ON u.id = g.user_id "
        "WHERE u.public_id = :p ORDER BY e.seq_no",
        {"p": account.public_id},
    )
    return [r[0] for r in rows]


async def _eligible(env: P6Env, account: Account) -> bool:
    count = await scalar(
        env,
        "SELECT count(*) FROM core.promotion_eligibility e JOIN core.users u ON u.id = e.user_id "
        "WHERE u.public_id = :p",
        {"p": account.public_id},
    )
    return bool(count)


async def _consent(env: P6Env, account: Account, document: str, version: str) -> None:
    response = await env.api.client.post(
        "/v1/consents",
        json={"document_type": document, "version": version},
        headers=bearer(account.access_token),
    )
    assert response.status_code == 200, response.text


async def _claim(env: P6Env, account: Account, *, status: int = 201) -> dict[str, Any]:
    response = await env.api.post("/v1/promotions/bonus/claim", account)
    assert response.status_code == status, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def _total(env: P6Env, account: Account) -> int:
    uid = await user_id(env.db_urls, account.public_id)
    async with database(env.db_urls.admin) as admin, admin.transaction() as session:
        return await capacity.pooled_total(session, uid)


async def _status(env: P6Env, account: Account, status: str, actor: Actor = STAFF) -> str | None:
    """What a P8 status event or a P10 staff action does: change the status, call the hook."""
    uid = await user_id(env.db_urls, account.public_id)
    await set_user_status(env.db_urls.migrator, status, user_id=uid)
    async with database(env.db_urls.admin) as admin, admin.transaction() as session:
        return await first_1000.apply_account_status(
            session, user_id=uid, new_status=status, actor=actor, reason=f"Account {status}"
        )


async def test_the_final_document_grants_the_bonus_in_the_same_transaction(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        account = await env.api.auth.sign_up(env.next_phone(), "newcomer")
        assert await _grants(env, account) == []  # registered, but the terms gate is open
        await _consent(env, account, "TERMS", "t-1")
        assert not await _eligible(env, account)  # one mandatory document still missing
        assert await _grants(env, account) == []
        await _consent(env, account, "PRIVACY", "p-1")
        # Granted by the consent request itself: no purchase, no referral, no worker.
        assert await _eligible(env, account)
        [(slot, amount, _)] = await _grants(env, account)
        assert slot == 1
        assert 80_000 <= amount <= 99_900
        assert amount % 100 == 0
        assert await _campaign(env) == (9999, "OPEN")
        assert await _promo_entries(env, account) == []  # credited only when claimed (D-124)
        assert await _events(env, account) == ["GRANTED"]
        # The grant and the consent share one transaction.
        same_tx = await scalar(
            env,
            "SELECT count(DISTINCT xmin::text) FROM ("
            "SELECT xmin FROM ledger.promotion_grants UNION ALL "
            "SELECT c.xmin FROM core.consent_records c JOIN core.users u ON u.id = c.user_id "
            "WHERE u.public_id = :p AND c.document_type = 'PRIVACY') x",
            {"p": account.public_id},
        )
        assert same_tx == 1
        audited = await scalar(
            env,
            "SELECT after_snapshot->>'slot_no' FROM audit.audit_logs "
            "WHERE action = 'promotion.bonus_granted'",
        )
        assert audited == "1"
        # Accepting the same document again, or newer terms later, never grants twice.
        await _consent(env, account, "PRIVACY", "p-1")
        await publish(
            db_urls,
            "consent.requirements",
            {**CONSENT_POLICY, "documents": {"TERMS": "t-2", "PRIVACY": "p-1"}},
        )
        await _consent(env, account, "TERMS", "t-2")
        assert len(await _grants(env, account)) == 1
        assert await _campaign(env) == (9999, "OPEN")


async def test_duplicate_failed_and_abandoned_registrations_take_no_slot(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        existing = await env.member("original")
        assert await _campaign(env) == (9999, "OPEN")
        # The same phone again: no second account, so no second slot.
        duplicate = await env.api.auth.verify(existing.phone)
        assert duplicate.json()["data"]["outcome"] == "SIGNED_IN"
        # A registration that fails (a taken username) and one abandoned after OTP.
        ticket = await env.api.auth.ticket(env.next_phone())
        assert (await env.api.auth.register(ticket, "original")).status_code == 409
        await env.api.auth.ticket(env.next_phone())
        # An account that never accepts the terms.
        await env.api.auth.sign_up(env.next_phone(), "neveraccepts")
        assert await _campaign(env) == (9999, "OPEN")
        assert len(await _grants(env)) == 1


async def test_concurrent_final_consents_at_the_last_slots(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        await owner_sql(
            db_urls,
            "UPDATE core.promotion_campaigns SET remaining_slots = 2 WHERE code = 'FIRST_1000'",
        )
        accounts = [await env.api.auth.sign_up(env.next_phone(), f"lastslot{i}") for i in range(6)]
        for account in accounts:
            await _consent(env, account, "TERMS", "t-1")
        responses = await asyncio.gather(
            *(
                env.api.client.post(
                    "/v1/consents",
                    json={"document_type": "PRIVACY", "version": "p-1"},
                    headers=bearer(account.access_token),
                )
                for account in accounts
            )
        )
        # Every consent succeeds; exactly two of them take the last two slots.
        assert [r.status_code for r in responses] == [200] * 6
        assert await _campaign(env) == (0, "CLOSED")
        assert [g[0] for g in await _grants(env)] == [9999, 10000]
        late = await env.member("afterclose")
        assert await _grants(env, late) == []  # closed: nothing more, ever
        assert await _campaign(env) == (0, "CLOSED")


async def test_the_counter_never_goes_below_zero_or_skips(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        await env.member("counterprobe")  # accepting the terms claims one slot at once
        update = "UPDATE core.promotion_campaigns SET "
        for change in (
            "remaining_slots = -1",
            "remaining_slots = remaining_slots - 2",
            "remaining_slots = remaining_slots + 1",
            "total_slots = 5000, remaining_slots = remaining_slots - 1",
        ):
            await expect_sqlstate(db_urls.migrator, update + change, CHECK_VIOLATION)
        await expect_sqlstate(
            db_urls.migrator, "DELETE FROM core.promotion_campaigns", RAISE_EXCEPTION
        )
        # The consumer API role cannot touch the counter at all.
        await expect_sqlstate(
            db_urls.app,
            "UPDATE core.promotion_campaigns SET remaining_slots = remaining_slots - 1",
            PERMISSION_DENIED,
        )
        assert await _campaign(env) == (9999, "OPEN")  # untouched by every refused change


async def test_the_last_one_thousand_slots_grant_exactly_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        # The last 1,000 of the 10,000 slots (fixture: the counter set as the owner would find it).
        await owner_sql(
            db_urls,
            "UPDATE core.promotion_campaigns SET remaining_slots = 1000 WHERE code = 'FIRST_1000'",
        )
        # 1,003 accounts that accepted every mandatory document (bulk fixture, owner path).
        await owner_sql(
            db_urls,
            "INSERT INTO core.users (id, public_id, username, phone_encrypted, phone_key_version, "
            "phone_lookup_hash, phone_hmac_key_version, phone_last4) "
            "SELECT gen_random_uuid(), 'USR-' || lpad(upper(to_hex(n)), 12, '0'), 'bulk' || n, "
            "'\\x00', 1, sha256(('bulk' || n)::bytea), 1, '0000' "
            "FROM generate_series(1, 1003) AS n",
        )
        await owner_sql(
            db_urls,
            "INSERT INTO core.consent_records (id, user_id, document_type, document_version) "
            "SELECT gen_random_uuid(), u.id, d.doc, d.version FROM core.users u "
            "CROSS JOIN (VALUES ('TERMS', 't-1'), ('PRIVACY', 'p-1')) AS d(doc, version) "
            "WHERE u.username LIKE 'bulk%'",
        )
        version = await scalar(
            env,
            "SELECT max(version) FROM core.policy_versions "
            "WHERE policy_key = 'consent.requirements'",
        )
        # The consumer role runs the trusted claim once per account, as the consent would.
        async with database(db_urls.app) as app:
            for uid in [
                row[0]
                for row in await execute(
                    db_urls.migrator,
                    "SELECT id FROM core.users WHERE username LIKE 'bulk%' ORDER BY username",
                )
            ]:
                async with app.transaction() as session:
                    await first_1000.claim_on_terms_completed(
                        session,
                        user_id=uid,
                        user_public_id="USR-BULK",
                        consent_policy_version=version,
                    )
        assert await _campaign(env) == (0, "CLOSED")
        summary = await execute(
            db_urls.migrator,
            "SELECT count(*), count(DISTINCT slot_no), count(DISTINCT user_id), min(slot_no), "
            "max(slot_no), min(amount_paise), max(amount_paise), count(DISTINCT amount_paise), "
            "count(*) FILTER (WHERE amount_paise % 100 <> 0) FROM ledger.promotion_grants",
        )
        count, slots, users, low, high, smallest, largest, distinct, off_grid = summary[0]
        assert (count, slots, users, low, high) == (1000, 1000, 1000, 9001, 10000)
        # ₹800–₹999 inclusive, whole rupees, and spread across the range (200 values).
        assert 80_000 <= smallest <= 80_500
        assert 99_400 <= largest <= 99_900
        assert distinct >= 180
        assert off_grid == 0
        credit_rows = await scalar(
            env,
            "SELECT count(*) FROM ledger.resale_capacity_adjustments "
            "WHERE source_type = 'PROMOTIONAL_BONUS'",
        )
        assert credit_rows == 0  # nothing is credited before a claim (D-124)


async def test_a_failed_transaction_consumes_no_slot(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        account = await env.api.auth.sign_up(env.next_phone(), "unlucky")
        await _consent(env, account, "TERMS", "t-1")

        async def broken(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("the outbox write failed")

        # A failure after the claim, inside the same consent transaction.
        monkeypatch.setattr(first_1000, "enqueue_event", broken)
        failed = await env.api.client.post(
            "/v1/consents",
            json={"document_type": "PRIVACY", "version": "p-1"},
            headers=bearer(account.access_token),
        )
        assert failed.status_code == 500  # a generic error; no internals are returned
        assert failed.json()["error"]["code"] == "INTERNAL_ERROR"
        # The whole transaction rolled back: not even the consent was recorded.
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM core.consent_records c JOIN core.users u ON u.id = c.user_id "
                "WHERE u.public_id = :p AND c.document_type = 'PRIVACY'",
                {"p": account.public_id},
            )
            == 0
        )
        assert await _campaign(env) == (10000, "OPEN")
        assert await _grants(env) == []
        assert not await _eligible(env, account)
        assert (
            await scalar(
                env,
                "SELECT count(*) FROM ledger.resale_capacity_adjustments "
                "WHERE source_type = 'PROMOTIONAL_BONUS'",
            )
            == 0
        )
        monkeypatch.undo()
        await _consent(env, account, "PRIVACY", "p-1")  # the retry claims slot 1
        assert [g[0] for g in await _grants(env, account)] == [1]
        assert await _campaign(env) == (9999, "OPEN")


async def test_a_restriction_locks_and_an_unblock_restores(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("lifecycle")
        [(_, amount, _)] = await _grants(env, member)
        assert await _total(env, member) == 0  # not claimed yet
        await _claim(env, member)
        grant_before = await execute(
            db_urls.migrator, "SELECT * FROM ledger.promotion_grants ORDER BY id"
        )
        base = await _total(env, member)
        assert base == amount  # counted under POOLED (enabled in this environment)

        assert await _status(env, member, "FROZEN") == "LOCKED"
        assert await _total(env, member) == base - amount
        assert await _status(env, member, "BLOCKED") is None  # already locked
        assert await _status(env, member, "ACTIVE") == "UNLOCKED"  # a legitimate unblock
        assert await _total(env, member) == base
        assert await _status(env, member, "SUSPENDED") == "LOCKED"
        assert await _status(env, member, "ACTIVE") == "UNLOCKED"  # every restriction reverses
        assert await _total(env, member) == base

        assert await _events(env, member) == [
            "GRANTED",
            "LOCKED",
            "UNLOCKED",
            "LOCKED",
            "UNLOCKED",
        ]
        assert await _promo_entries(env, member) == [
            ("PROMOTIONAL_BONUS", amount),
            ("PROMOTIONAL_BONUS_LOCK", -amount),
            ("PROMOTIONAL_BONUS_UNLOCK", amount),
            ("PROMOTIONAL_BONUS_LOCK", -amount),
            ("PROMOTIONAL_BONUS_UNLOCK", amount),
        ]
        # The original grant is never modified or deleted.
        assert (
            await execute(db_urls.migrator, "SELECT * FROM ledger.promotion_grants ORDER BY id")
            == grant_before
        )
        grant_id = grant_before[0][0]
        for statement in (
            f"UPDATE ledger.promotion_grants SET amount_paise = 1 WHERE id = '{grant_id}'",
            f"DELETE FROM ledger.promotion_grants WHERE id = '{grant_id}'",
        ):
            await expect_sqlstate(db_urls.migrator, statement, RAISE_EXCEPTION)
        actions = await execute(
            db_urls.migrator,
            "SELECT action, actor_id FROM audit.audit_logs WHERE action LIKE 'promotion.bonus_%' "
            "ORDER BY created_at",
        )
        assert [a[0] for a in actions] == [
            "promotion.bonus_granted",
            "promotion.bonus_claimed",
            "promotion.bonus_locked",
            "promotion.bonus_unlocked",
            "promotion.bonus_locked",
            "promotion.bonus_unlocked",
        ]
        assert actions[-1][1] == "staff:test"


async def test_there_is_no_permanent_restriction(db_urls: DbUrls) -> None:
    """Owner D-076 item 2: PERMANENTLY_RESTRICTED is retired; no account can enter it, so no
    bonus is ever revoked."""
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("nopermanent")
        uid = await user_id(db_urls, member.public_id)
        await expect_sqlstate(
            db_urls.migrator,
            "SELECT core.change_user_status("
            f"'{uid}', 'PERMANENTLY_RESTRICTED', 'TEST', 'test', 'SYSTEM', 'test', NULL)",
            CHECK_VIOLATION,
        )
        assert await _events(env, member) == ["GRANTED"]
        assert not hasattr(first_1000, "revoke_bonus")


async def test_an_already_restricted_account_still_receives_the_grant(db_urls: DbUrls) -> None:
    """Owner D-075: once the D-073 registration and terms conditions are met, the grant is made
    whatever the account status; the status sets only the bonus's usable capacity state."""
    async with p6_env(db_urls, promotion=True) as env:
        statuses = ("FROZEN", "BLOCKED", "SUSPENDED")
        granted: dict[str, tuple[Account, int]] = {}
        for n, status in enumerate(statuses, start=1):
            account = await env.api.auth.sign_up(env.next_phone(), f"restricted{n}")
            await _consent(env, account, "TERMS", "t-1")
            uid = await user_id(db_urls, account.public_id)
            await set_user_status(db_urls.migrator, status, user_id=uid)
            await _consent(env, account, "PRIVACY", "p-1")  # the final required document
            [(slot, amount, _)] = await _grants(env, account)
            assert slot == n
            assert 80000 <= amount <= 99900
            assert await _eligible(env, account)
            assert await _events(env, account) == ["GRANTED", "LOCKED"]
            assert await _promo_entries(env, account) == []  # nothing before the claim
            # A locked bonus can be claimed: the credit and its lock are written together.
            claimed = await _claim(env, account)
            assert claimed["state"] == "LOCKED"
            # Both entries share the transaction's timestamp, so compare them unordered.
            assert sorted(await _promo_entries(env, account)) == sorted(
                [("PROMOTIONAL_BONUS", amount), ("PROMOTIONAL_BONUS_LOCK", -amount)]
            )
            assert await _total(env, account) == 0  # nothing usable while restricted
            granted[status] = (account, amount)
        assert await _campaign(env) == (10000 - len(statuses), "OPEN")
        audits = await execute(
            db_urls.migrator,
            "SELECT action, count(*) FROM audit.audit_logs WHERE action LIKE 'promotion.bonus_%' "
            "GROUP BY action",
        )
        assert dict(audits) == {
            "promotion.bonus_granted": 3,
            "promotion.bonus_locked": 3,
            "promotion.bonus_claimed": 3,
        }
        # A legitimate unblock restores a bonus locked at grant time.
        frozen, amount = granted["FROZEN"]
        assert await _status(env, frozen, "ACTIVE") == "UNLOCKED"
        assert await _total(env, frozen) == amount
        assert await _events(env, frozen) == ["GRANTED", "LOCKED", "UNLOCKED"]


async def test_the_database_guards_the_promotion(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("guarded")
        uid = await user_id(db_urls, member.public_id)
        grant_id, amount = (
            await execute(
                db_urls.migrator,
                "SELECT id, amount_paise FROM ledger.promotion_grants WHERE user_id = :u",
                {"u": uid},
            )
        )[0]

        def event(kind: str, seq: int) -> str:
            return (
                "INSERT INTO ledger.promotion_grant_events (id, grant_id, seq_no, event_type, "
                f"cause, actor, reason) VALUES (gen_random_uuid(), '{grant_id}', {seq}, '{kind}', "
                "'probe', 'test', 'probe')"
            )

        await expect_sqlstate(db_urls.admin, event("UNLOCKED", 2), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("LOCKED", 3), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.admin, event("GRANTED", 2), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.app, event("LOCKED", 2), PERMISSION_DENIED)
        # A promotional capacity entry must equal its grant, and only the admin role writes.
        probe = (
            "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
            "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) VALUES "
            f"(gen_random_uuid(), 'ADJ-7F42K91QXM3A', '{uid}', {{amount}}, 'DELTA', 'probe', "
            f"'SYSTEM', 'PROMOTIONAL_BONUS', gen_random_uuid())"
        )
        await expect_sqlstate(db_urls.admin, probe.format(amount=amount), CHECK_VIOLATION)
        await expect_sqlstate(db_urls.app, probe.format(amount=amount), PERMISSION_DENIED)
        # The consumer role writes none of the promotion tables itself: it may only EXECUTE
        # the trusted claim, which grants nothing to an account without its consents.
        stranger = await env.api.auth.sign_up(env.next_phone(), "noconsents")
        stranger_id = await user_id(db_urls, stranger.public_id)
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO core.promotion_eligibility (id, campaign_id, user_id, "
            "consent_policy_version) SELECT gen_random_uuid(), id, "
            f"'{stranger_id}', 1 FROM core.promotion_campaigns",
            PERMISSION_DENIED,
        )
        claimed = await execute(
            db_urls.app,
            f"SELECT * FROM ledger.claim_first_1000_bonus('{stranger_id}', 1, 'probe')",
        )
        assert claimed == []
        await expect_sqlstate(
            db_urls.app, "SELECT ledger.random_public_id('PRM')", PERMISSION_DENIED
        )
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO ledger.promotion_grants (id, public_id, campaign_id, user_id, slot_no, "
            "amount_paise, eligible_at) SELECT gen_random_uuid(), 'PRM-7F42K91QXM3A', id, "
            f"'{stranger_id}', 2, 30000, now() FROM core.promotion_campaigns",
            PERMISSION_DENIED,
        )


async def test_the_admin_dashboard_count_is_available(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        await env.member("counted")
        async with database(db_urls.admin) as admin, admin.transaction() as session:
            status = await first_1000.campaign_status(session)
        assert status == first_1000.CampaignStatus("FIRST_1000", 10000, 9999, "OPEN")


async def test_the_user_claims_the_bonus_once(db_urls: DbUrls) -> None:
    """Owner D-124: the amount is shown before the claim; the claim credits it exactly once and
    puts "You have claimed …" in the Message Box, leading to the bonus rule book."""
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("claimer")
        [(_, amount, _)] = await _grants(env, member)
        status = (await env.api.get("/v1/promotions/bonus", member)).json()["data"]
        assert status["claimable"] is True
        assert status["bonus"]["amount"]["amount_paise"] == amount
        assert status["bonus"]["claimed"] is False
        assert "total_slots" not in str(status)  # the campaign size stays private
        assert "remaining" not in str(status)
        assert await _total(env, member) == 0

        claimed = await _claim(env, member)
        assert claimed["amount"]["amount_paise"] == amount
        assert claimed["state"] == "USABLE"
        assert await _promo_entries(env, member) == [("PROMOTIONAL_BONUS", amount)]
        assert await _total(env, member) == amount
        # A second claim (new key) returns the first one and writes nothing.
        again = await _claim(env, member, status=200)
        assert again["claim_id"] == claimed["claim_id"]
        assert await _promo_entries(env, member) == [("PROMOTIONAL_BONUS", amount)]
        status = (await env.api.get("/v1/promotions/bonus", member)).json()["data"]
        assert status["claimable"] is False
        assert status["bonus"]["claimed"] is True

        await run_notifier(db_urls, RecordingSender())
        rows = [r for r in await notifications(db_urls, member) if r["category"] == "REWARD"]
        assert [r["template"] for r in rows] == ["PROMOTION_BONUS_CLAIMED"]
        assert rows[0]["push"] is False
        assert rows[0]["target_type"] == "BONUS_RULES"
        body = await scalar(
            env,
            "SELECT body FROM core.notifications WHERE public_id = :p",
            {"p": rows[0]["public_id"]},
        )
        display = claimed["amount"]["display"]
        assert body.startswith(f"You have claimed {display}. You can use it during your product")


async def test_no_grant_means_nothing_to_claim(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:  # the campaign stays closed in this environment
        member = await env.member("nogrant")
        status = (await env.api.get("/v1/promotions/bonus", member)).json()["data"]
        assert status == {"claimable": False, "bonus": None}
        response = await env.api.post("/v1/promotions/bonus/claim", member)
        assert response.status_code == 404
        assert await _promo_entries(env, member) == []


async def test_concurrent_claims_credit_once(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("racer")
        [(_, amount, _)] = await _grants(env, member)
        results = await asyncio.gather(
            *(env.api.post("/v1/promotions/bonus/claim", member) for _ in range(6))
        )
        assert sorted(r.status_code for r in results) == [200, 200, 200, 200, 200, 201]
        assert len({r.json()["data"]["claim_id"] for r in results}) == 1
        assert await _promo_entries(env, member) == [("PROMOTIONAL_BONUS", amount)]
        claims = await scalar(env, "SELECT count(*) FROM ledger.promotion_grant_claims")
        assert claims == 1


async def test_a_lock_before_the_claim_moves_no_capacity(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("earlylock")
        [(_, amount, _)] = await _grants(env, member)
        assert await _status(env, member, "FROZEN") == "LOCKED"
        assert await _status(env, member, "ACTIVE") == "UNLOCKED"
        assert await _status(env, member, "BLOCKED") == "LOCKED"
        assert await _promo_entries(env, member) == []  # events only before the claim
        assert await _events(env, member) == ["GRANTED", "LOCKED", "UNLOCKED", "LOCKED"]
        claimed = await _claim(env, member)
        assert claimed["state"] == "LOCKED"
        assert await _total(env, member) == 0  # credited and locked together
        assert await _status(env, member, "ACTIVE") == "UNLOCKED"
        assert await _total(env, member) == amount


async def test_the_consumer_role_cannot_write_a_claim(db_urls: DbUrls) -> None:
    async with p6_env(db_urls, promotion=True) as env:
        member = await env.member("noforge")
        uid = await user_id(db_urls, member.public_id)
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO ledger.promotion_grant_claims (id, public_id, grant_id, user_id, actor) "
            f"SELECT gen_random_uuid(), 'PBC-7F42K91QXM3A', id, '{uid}', 'x' "
            "FROM ledger.promotion_grants",
            PERMISSION_DENIED,
        )
        await _claim(env, member)
        await expect_sqlstate(
            db_urls.migrator, "DELETE FROM ledger.promotion_grant_claims", RAISE_EXCEPTION
        )
