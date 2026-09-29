"""False / non-genuine UTR incidents and the account penalty obligation (PDF §0A, §18, §21A;
owner decisions D-076 item 4 and Q-054; D-077). From the third incident a penalty case opens; an
admin enters the exact penalty (no formula, fixed amount, minimum or maximum)."""

from __future__ import annotations

from typing import Any

import pytest

from strading.core.errors import AppError
from strading.penalties import false_utr
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    execute,
    expect_sqlstate,
)
from tests.integration.order_helpers import (
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    p6_env,
    scalar,
    submit_evidence,
)
from tests.integration.p8_helpers import (
    ADMIN,
    FINANCE,
    MODERATOR,
    PRICE,
    SUPPORT,
    admin_session,
    points,
    uid_of,
    under_review,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CHECK_VIOLATION = "23514"
PENALTY = 25_000  # the exact amount the admin enters for this case (₹250)


async def _mark(db_urls: DbUrls, order_id: str, principal: object = FINANCE) -> Any:
    async with admin_session(db_urls) as session:
        return await false_utr.mark_false_utr(
            session, principal, order_public_id=order_id, reason="No genuine payment found"
        )


async def _apply(db_urls: DbUrls, incident: str, amount: Any, principal: object = ADMIN) -> str:
    async with admin_session(db_urls) as session:
        return await false_utr.apply_penalty(
            session,
            principal,
            incident_public_id=incident,
            amount_paise=amount,
            reason="Third false UTR after the buyer asked for help; penalty set by the admin",
        )


async def _error(awaitable: Any) -> str:
    with pytest.raises(AppError) as caught:
        await awaitable
    return caught.value.code.value


async def _balance(db_urls: DbUrls, uid: object) -> int:
    rows = await execute(
        db_urls.migrator,
        "SELECT COALESCE(balance, 0) FROM ledger.account_penalty_balances WHERE user_id = :u",
        {"u": uid},
    )
    return int(rows[0][0]) if rows else 0


async def _cases(db_urls: DbUrls, uid: object) -> list[tuple[str, str, Any]]:
    rows = await execute(
        db_urls.migrator,
        "SELECT public_id, status, detail FROM core.risk_review_cases "
        "WHERE subject_id = :u AND reason_code = 'FALSE_UTR_PENALTY' ORDER BY created_at",
        {"u": uid},
    )
    return [(r[0], r[1], r[2]) for r in rows]


async def _penalized(env: P6Env, buyer: Account) -> tuple[list[Any], str]:
    """Three incidents, then the admin's penalty on the third."""
    marked = [await _mark(env.db_urls, await under_review(env, buyer)) for _ in range(3)]
    entry = await _apply(env.db_urls, marked[2].incident_id, PENALTY)
    return marked, entry


async def test_the_third_incident_opens_a_case_and_the_admin_sets_the_penalty(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("falseutrbuyer")
        uid = await uid_of(env, buyer)
        first = await under_review(env, buyer)
        # Only staff who decide payment reviews may mark an incident.
        for principal in (SUPPORT, MODERATOR, object()):
            assert await _error(_mark(db_urls, first, principal)) == "FORBIDDEN"
        marked = [await _mark(db_urls, first)]
        assert await _error(_mark(db_urls, first)) == "CONFLICT_STATE"  # once per order
        second = await under_review(env, buyer)
        marked.append(await _mark(db_urls, second, ADMIN))
        assert [(m.incident_no, m.penalty_case_id) for m in marked] == [(1, None), (2, None)]
        assert await _cases(db_urls, uid) == []
        third = await under_review(env, buyer)
        marked.append(await _mark(db_urls, third))
        # The threshold opens the admin's penalty case; nothing is deducted automatically and
        # there is no penalty policy (owner, Q-054).
        assert marked[2].incident_no == 3
        [(case, status, detail)] = await _cases(db_urls, uid)
        assert (case, status) == (marked[2].penalty_case_id, "OPEN")
        assert detail == {"incidents": [marked[2].incident_id], "decisions": {}}
        assert await _balance(db_urls, uid) == 0
        assert (
            await scalar(
                env, "SELECT count(*) FROM core.policy_versions WHERE policy_key LIKE 'penalt%'"
            )
            == 0
        )
        # Only an admin decides; the amount must be a valid positive amount; only a qualifying
        # incident awaiting a decision.
        assert await _error(_apply(db_urls, marked[2].incident_id, PENALTY, FINANCE)) == "FORBIDDEN"
        assert await _error(_apply(db_urls, marked[2].incident_id, PENALTY, SUPPORT)) == "FORBIDDEN"
        for bad in (0, -5, 1.5, "250"):
            assert await _error(_apply(db_urls, marked[2].incident_id, bad)) == "VALIDATION_ERROR"
        assert await _error(_apply(db_urls, marked[0].incident_id, PENALTY)) == "CONFLICT_STATE"
        entry = await _apply(db_urls, marked[2].incident_id, PENALTY)
        assert await _balance(db_urls, uid) == -PENALTY
        row = await execute(
            db_urls.migrator,
            "SELECT e.amount_paise, e.actor_id, e.basis_amount_paise, c.public_id, e.reason "
            "FROM ledger.account_penalty_entries e JOIN core.risk_review_cases c "
            "ON c.id = e.case_id WHERE e.public_id = :p",
            {"p": entry},
        )
        assert row[0][:4] == (-PENALTY, "STF-ADMIN", PRICE, case)
        assert (await _cases(db_urls, uid))[0][1] == "RESOLVED"
        assert await _error(_apply(db_urls, marked[2].incident_id, PENALTY)) == "CONFLICT_STATE"
        # A later incident goes through the same admin decision (no formula): another exact
        # amount, and the balance goes further negative (it carries forward) ...
        fourth = await _mark(db_urls, await under_review(env, buyer))
        assert fourth.incident_no == 4
        assert fourth.penalty_case_id not in (None, case)
        await _apply(db_urls, fourth.incident_id, 7_777)
        assert await _balance(db_urls, uid) == -(PENALTY + 7_777)
        # ... or the admin decides that no penalty is due.
        fifth = await _mark(db_urls, await under_review(env, buyer))
        async with admin_session(db_urls) as session:
            await false_utr.decide_no_penalty(
                session, ADMIN, incident_public_id=fifth.incident_id, reason="Bank delay proven"
            )
        assert await _balance(db_urls, uid) == -(PENALTY + 7_777)
        assert [c[1] for c in await _cases(db_urls, uid)] == ["RESOLVED"] * 3
        # Marking never changes the order and never deducts behaviour points (D-076).
        for order_id in (first, second, third):
            assert (await order_row(env, order_id))["status"] == "UNDER_REVIEW"
        assert await points(db_urls, uid) == 100
        actions = await execute(
            db_urls.migrator,
            "SELECT action FROM audit.audit_logs WHERE action LIKE 'false_utr.%' "
            "OR action LIKE 'penalty.%' ORDER BY chain_position",
        )
        assert [a[0] for a in actions] == [
            "false_utr.marked",
            "false_utr.marked",
            "false_utr.marked",
            "penalty.applied",
            "false_utr.marked",
            "penalty.applied",
            "false_utr.marked",
            "penalty.not_applied",
        ]
        # The database insists on the buyer's penalty case too.
        third_incident = await scalar(
            env, "SELECT id FROM core.false_utr_incidents WHERE incident_no = 3"
        )
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.account_penalty_entries (id, public_id, user_id, entry_type, "
            "amount_paise, incident_id, actor_type, actor_id, reason) VALUES (gen_random_uuid(), "
            f"'PEN-000000000009', '{uid}', 'FALSE_UTR_PENALTY', -100, '{third_incident}', "
            "'ADMIN', 'x', 'x')",
            CHECK_VIOLATION,
        )


async def test_a_future_purchase_shows_the_penalty_but_the_seller_gets_only_the_price(
    db_urls: DbUrls,
) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("penaltybuyer")
        uid = await uid_of(env, buyer)
        await _penalized(env, buyer)
        seller = await env.member("penaltyseller")
        listing = await listing_for_sale(env, seller)
        created = await create_order(env, buyer, listing)
        order_id = str(created["order_id"])
        assert created["outstanding_penalty"] == {
            "penalty": {"amount_paise": PENALTY, "display": "₹250"},
            "total_obligation": {"amount_paise": PRICE + PENALTY, "display": "₹2,379"},
            "payable_to_seller": {"amount_paise": PRICE, "display": "₹2,129"},
            "note": created["outstanding_penalty"]["note"],
        }
        assert created["amount"]["amount_paise"] == PRICE
        seller_view = (await env.api.get(f"/v1/orders/{order_id}", seller)).json()["data"]
        assert seller_view["outstanding_penalty"] is None  # the seller never sees it
        # The purchase completes on the price alone: reward, capacity and seller earnings are
        # computed from the price; the penalty stays outstanding (settled only by staff).
        utr = "499988877766"  # a UTR the held orders did not use
        await submit_evidence(env, buyer, order_id, "BUYER", amount_paise=PRICE, utr=utr)
        await submit_evidence(env, seller, order_id, "SELLER", amount_paise=PRICE, utr=utr)
        row = await order_row(env, order_id)
        assert row["status"] == "COMPLETED"
        reward = await scalar(
            env,
            "SELECT amount_paise FROM ledger.reward_ledger WHERE source_order_id = :o "
            "AND entry_type = 'PURCHASE_REWARD'",
            {"o": row["id"]},
        )
        assert reward == PRICE * 620 // 10_000 + 500
        lot = await scalar(
            env,
            "SELECT principal_value_paise + reward_value_paise FROM ledger.resale_capacity_lots "
            "WHERE source_order_id = :o",
            {"o": row["id"]},
        )
        assert lot in (None, PRICE + reward)
        gross = await scalar(
            env,
            "SELECT gross_entitlement_paise FROM ledger.settlements WHERE order_id = :o",
            {"o": row["id"]},
        )
        assert gross == PRICE
        assert await _balance(db_urls, uid) == -PENALTY


async def test_settlements_reversals_and_immutability(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("settlebuyer")
        uid = await uid_of(env, buyer)
        _, penalty_id = await _penalized(env, buyer)

        async def settle(amount: int, principal: object = FINANCE) -> str:
            async with admin_session(db_urls) as session:
                return await false_utr.record_settlement(
                    session,
                    principal,
                    user_public_id=buyer.public_id,
                    amount_paise=amount,
                    reason="Settled through the approved administrative channel",
                )

        async def reverse() -> str:
            async with admin_session(db_urls) as session:
                return await false_utr.reverse_penalty(
                    session, ADMIN, penalty_entry_id=penalty_id, reason="Staff correction"
                )

        assert await _error(settle(100, SUPPORT)) == "FORBIDDEN"
        await settle(1_000)
        assert await _balance(db_urls, uid) == -(PENALTY - 1_000)
        assert await _error(settle(PENALTY)) == "VALIDATION_ERROR"  # never more than owed
        assert await _error(reverse()) == "CONFLICT_STATE"  # would turn into a credit
        await settle(PENALTY - 1_000)
        assert await _balance(db_urls, uid) == 0
        entries = await execute(
            db_urls.migrator,
            "SELECT entry_type, amount_paise FROM ledger.account_penalty_entries "
            "WHERE user_id = :u ORDER BY created_at",
            {"u": uid},
        )
        assert entries == [
            ("FALSE_UTR_PENALTY", -PENALTY),
            ("SETTLEMENT", 1_000),
            ("SETTLEMENT", PENALTY - 1_000),
        ]
        for statement in (
            "UPDATE ledger.account_penalty_entries SET amount_paise = -1",
            "DELETE FROM ledger.account_penalty_entries",
            "UPDATE core.false_utr_incidents SET reason = 'x'",
        ):
            await expect_sqlstate(db_urls.migrator, statement, RAISE_EXCEPTION)
        await expect_sqlstate(
            db_urls.app,
            "INSERT INTO ledger.account_penalty_entries (id, public_id, user_id, entry_type, "
            f"amount_paise, actor_type, actor_id, reason) VALUES (gen_random_uuid(), "
            f"'PEN-000000000000', '{uid}', 'SETTLEMENT', 1, 'ADMIN', 'x', 'x')",
            PERMISSION_DENIED,
        )
        # A penalty needs the third or a later incident and the penalty case (database).
        first_incident, case_id = (
            await execute(
                db_urls.migrator,
                "SELECT i.id, c.id FROM core.false_utr_incidents i, core.risk_review_cases c "
                "WHERE i.incident_no = 1 AND c.reason_code = 'FALSE_UTR_PENALTY'",
            )
        )[0]
        await expect_sqlstate(
            db_urls.admin,
            "INSERT INTO ledger.account_penalty_entries (id, public_id, user_id, entry_type, "
            "amount_paise, incident_id, case_id, actor_type, actor_id, reason) VALUES "
            f"(gen_random_uuid(), 'PEN-000000000001', '{uid}', 'FALSE_UTR_PENALTY', -100, "
            f"'{first_incident}', '{case_id}', 'ADMIN', 'x', 'x')",
            CHECK_VIOLATION,
        )
        # The consumer API cannot record incidents either.
        await expect_sqlstate(
            db_urls.app, "DELETE FROM core.false_utr_incidents", PERMISSION_DENIED
        )


async def test_a_penalty_can_be_reversed_while_outstanding(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        buyer = await env.member("reversebuyer")
        uid = await uid_of(env, buyer)
        _, penalty_id = await _penalized(env, buyer)
        async with admin_session(db_urls) as session:
            await false_utr.reverse_penalty(
                session,
                ADMIN,
                penalty_entry_id=penalty_id,
                reason="The third incident was a bank delay, not a false UTR",
            )
        assert await _balance(db_urls, uid) == 0
        with pytest.raises(AppError):
            async with admin_session(db_urls) as session:
                await false_utr.reverse_penalty(
                    session, ADMIN, penalty_entry_id=penalty_id, reason="again"
                )
