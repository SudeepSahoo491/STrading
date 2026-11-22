"""D-147 and D-150 (owner, 2026-11-22): a purchase always raises the buyer's selling capacity by
its price + reward, and the reward messages name their exact amounts.

* A completed "Personal use" purchase (no resale right, so no capacity lot, D-049 item 7) adds its
  price and its purchase reward as two capacity credits, once each; the Balance Record shows them
  as "Purchased …" (Buy) and "Purchase reward" (Reward) for its order, exactly like a lot's two
  rows, and the remaining value grows by exactly price + reward.
* A resellable purchase is unchanged: its lot carries price and reward; no extra credit.
* The database refuses a credit that does not equal the recorded reward, or one for an order with
  a lot; a repeated credit changes nothing.
* The migration's backfill credits earlier purchases once, from the recorded reward only.
* Message Box: "Purchase reward added: ₹x.xx" to the buyer, "Sale reward added: ₹5.00" to the
  seller, from the ledger amounts, once each, without any capacity figure.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from strading.domain.money import format_inr_with_paise
from strading.listings import capacity
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, expect_sqlstate
from tests.integration.order_helpers import RUPEE, P6Env
from tests.integration.p8_helpers import uid_of
from tests.integration.p9_helpers import RecordingSender, one, p9_env, purchase, run_notifier

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 101 * RUPEE


async def _record(env: P6Env, account: Any, query: str) -> list[dict[str, Any]]:
    response = await env.api.get(f"/v1/balance-record?{query}", account)
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["data"]["items"]
    return items


async def _reward(db_urls: DbUrls, order_uuid: uuid.UUID) -> int:
    amount: int = await one(
        db_urls,
        "SELECT amount_paise FROM ledger.reward_ledger WHERE source_order_id = :o "
        "AND entry_type = 'PURCHASE_REWARD' AND reversal_of IS NULL",
        {"o": order_uuid},
    )
    return amount


async def _credits(
    db_urls: DbUrls, order_uuid: uuid.UUID, source: str = "PURCHASE_REWARD"
) -> list[int]:
    rows = await one(
        db_urls,
        "SELECT array_agg(amount_paise) FROM ledger.resale_capacity_adjustments "
        "WHERE source_type = :s AND source_ref = :o",
        {"o": order_uuid, "s": source},
    )
    return list(rows or [])


def _load_migration(name: str) -> Any:
    path = Path(__file__).parents[2] / f"migrations/versions/{name}.py"
    spec = importlib.util.spec_from_file_location(f"m_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


async def _run_backfill_twice(db_urls: DbUrls, migration: Any) -> tuple[int, int]:
    engine = create_async_engine(db_urls.migrator)
    try:
        async with engine.begin() as conn:
            first: int = await conn.run_sync(migration.backfill)
        async with engine.begin() as conn:
            second: int = await conn.run_sync(migration.backfill)
    finally:
        await engine.dispose()
    return first, second


async def test_a_personal_use_purchase_adds_price_and_reward_to_the_buyers_capacity(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        _seller, buyer, order_id, order_uuid = await purchase(
            env, price=PRICE, licence_type="PERSONAL_NO_RESALE"
        )
        reward = await _reward(db_urls, order_uuid)
        assert reward > 0
        assert (
            await one(
                db_urls,
                "SELECT count(*) FROM ledger.resale_capacity_lots WHERE source_order_id = :o",
                {"o": order_uuid},
            )
            == 0
        )  # no resale right: no lot (D-049 item 7) ...
        # ... but its price and its reward are credited, exactly once each (D-150, D-147).
        assert await _credits(db_urls, order_uuid, "PURCHASE_PRICE") == [PRICE]
        assert await _credits(db_urls, order_uuid) == [reward]

        income = await _record(env, buyer, "side=INCOME")
        assert [item["type"] for item in income[:2]] == ["PURCHASE_REWARD", "BUY"]
        row, bought = income[0], income[1]
        assert row["amount"]["amount_paise"] == reward
        assert row["reference"] == order_id
        assert "Purchase reward" in row["description"]
        assert row["category"] == "REWARD"
        assert bought["amount"]["amount_paise"] == PRICE
        assert bought["reference"] == order_id
        assert bought["description"].startswith("Purchased ")
        assert bought["category"] == "BUY"
        buy_only = await _record(env, buyer, "side=INCOME&category=BUY")
        assert [item["type"] for item in buy_only] == ["BUY"]
        assert (
            row["remaining_selling_capacity"]["amount_paise"]
            - bought["remaining_selling_capacity"]["amount_paise"]
            == reward
        )
        async with database(db_urls.app) as db, db.transaction() as session:
            total = await capacity.pooled_total(session, await uid_of(env, buyer))
        assert row["remaining_selling_capacity"]["amount_paise"] == total

        # A retry (a repeated finalization step, as the jobs worker runs it) changes nothing.
        async with database(db_urls.admin) as db, db.transaction() as session:
            again = await capacity.credit_capacity(
                session,
                user_id=await uid_of(env, buyer),
                source="PURCHASE_REWARD",
                source_ref=order_uuid,
                amount_paise=reward,
                reason="retry",
            )
            again_price = await capacity.credit_capacity(
                session,
                user_id=await uid_of(env, buyer),
                source="PURCHASE_PRICE",
                source_ref=order_uuid,
                amount_paise=PRICE,
                reason="retry",
            )
        assert again is None
        assert again_price is None
        assert await _credits(db_urls, order_uuid) == [reward]
        assert await _credits(db_urls, order_uuid, "PURCHASE_PRICE") == [PRICE]


async def test_a_resellable_purchase_keeps_its_lot_and_gets_no_extra_credit(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        _seller, buyer, _order_id, order_uuid = await purchase(env, price=PRICE)
        assert await _credits(db_urls, order_uuid) == []
        assert await _credits(db_urls, order_uuid, "PURCHASE_PRICE") == []
        kinds = [item["type"] for item in await _record(env, buyer, "side=INCOME")]
        assert kinds[:2] == ["PURCHASE_REWARD", "BUY"]  # the lot's two rows, as before


async def test_the_database_refuses_a_credit_that_is_not_the_recorded_reward(
    db_urls: DbUrls,
) -> None:
    async with p9_env(db_urls) as env:
        _s, buyer, _o, _personal = await purchase(
            env, price=PRICE, licence_type="PERSONAL_NO_RESALE"
        )
        _s2, buyer2, _o2, resellable = await purchase(env, price=PRICE)
        reward2 = await _reward(db_urls, resellable)

        def insert(
            user: uuid.UUID, amount: int, order: str, source: str = "PURCHASE_REWARD"
        ) -> str:
            return (
                "INSERT INTO ledger.resale_capacity_adjustments (id, public_id, user_id, "
                "amount_paise, adjustment_kind, reason, actor_type, source_type, source_ref) "
                f"VALUES (gen_random_uuid(), 'ADJ-{uuid.uuid4().hex[:12].upper()}', '{user}', "
                f"{amount}, 'DELTA', 'test', 'SYSTEM', '{source}', {order})"
            )

        # D-150: a price credit only for a completed order without a lot, at its own amount.
        await expect_sqlstate(
            db_urls.migrator,
            insert(await uid_of(env, buyer2), PRICE, f"'{resellable}'", "PURCHASE_PRICE"),
            "23514",
        )
        await expect_sqlstate(
            db_urls.migrator,
            insert(await uid_of(env, buyer), PRICE + 1, f"'{_personal}'", "PURCHASE_PRICE"),
            "23514",
        )
        await expect_sqlstate(
            db_urls.migrator,
            insert(await uid_of(env, buyer2), PRICE, f"'{_personal}'", "PURCHASE_PRICE"),
            "23514",
        )  # another user's order

        # A resellable purchase already carries its reward in its lot.
        await expect_sqlstate(
            db_urls.migrator,
            insert(await uid_of(env, buyer2), reward2, f"'{resellable}'"),
            "23514",
        )
        # No recorded reward behind it (any amount): refused.
        await expect_sqlstate(
            db_urls.migrator, insert(await uid_of(env, buyer), 1, "gen_random_uuid()"), "23514"
        )


async def test_the_backfill_credits_earlier_purchases_once(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p9_env(db_urls) as env:
        # A purchase finalized by the earlier code: no credit was made.
        async def no_credit(*args: Any, **kwargs: Any) -> str | None:
            if kwargs.get("source") == "PURCHASE_REWARD":
                return None
            return await original(*args, **kwargs)

        original = capacity.credit_capacity
        monkeypatch.setattr(capacity, "credit_capacity", no_credit)
        _s, _buyer, _o, order_uuid = await purchase(
            env, price=PRICE, licence_type="PERSONAL_NO_RESALE"
        )
        monkeypatch.setattr(capacity, "credit_capacity", original)
        assert await _credits(db_urls, order_uuid) == []

        migration = _load_migration("0032_purchase_reward_capacity")
        first, second = await _run_backfill_twice(db_urls, migration)
        assert first >= 1
        assert second == 0
        assert await _credits(db_urls, order_uuid) == [await _reward(db_urls, order_uuid)]
        audited = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'capacity.credit_recorded' "
            "AND after_snapshot->>'source_ref' = :o "
            "AND after_snapshot->>'source' = 'PURCHASE_REWARD'",
            {"o": str(order_uuid)},
        )
        assert audited == 1


async def test_the_price_backfill_credits_earlier_purchases_once(
    db_urls: DbUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with p9_env(db_urls) as env:
        # A purchase finalized by the D-147 code: its reward was credited, its price was not.
        async def no_price(*args: Any, **kwargs: Any) -> str | None:
            if kwargs.get("source") == "PURCHASE_PRICE":
                return None
            return await original(*args, **kwargs)

        original = capacity.credit_capacity
        monkeypatch.setattr(capacity, "credit_capacity", no_price)
        _s, _buyer, _o, order_uuid = await purchase(
            env, price=PRICE, licence_type="PERSONAL_NO_RESALE"
        )
        _s2, _buyer2, _o2, resellable = await purchase(env, price=PRICE)
        monkeypatch.setattr(capacity, "credit_capacity", original)
        assert await _credits(db_urls, order_uuid, "PURCHASE_PRICE") == []

        first, second = await _run_backfill_twice(
            db_urls, _load_migration("0033_purchase_price_capacity")
        )
        assert first >= 1
        assert second == 0
        assert await _credits(db_urls, order_uuid, "PURCHASE_PRICE") == [PRICE]
        assert await _credits(db_urls, resellable, "PURCHASE_PRICE") == []  # its lot has it
        audited = await one(
            db_urls,
            "SELECT count(*) FROM audit.audit_logs WHERE action = 'capacity.credit_recorded' "
            "AND after_snapshot->>'source_ref' = :o "
            "AND after_snapshot->>'source' = 'PURCHASE_PRICE'",
            {"o": str(order_uuid)},
        )
        assert audited == 1


async def test_reward_messages_name_the_exact_ledger_amounts_once(db_urls: DbUrls) -> None:
    async with p9_env(db_urls) as env:
        seller, buyer, _order_id, order_uuid = await purchase(
            env, price=PRICE, licence_type="PERSONAL_NO_RESALE"
        )
        await run_notifier(db_urls, RecordingSender())
        reward = await _reward(db_urls, order_uuid)

        async def messages(account: Any, template: str) -> list[tuple[str, str]]:
            rows = await one(
                db_urls,
                "SELECT array_agg(n.title || '|' || n.body) FROM core.notifications n "
                "JOIN core.users u ON u.id = n.user_id WHERE u.public_id = :u "
                "AND n.template_code = :t",
                {"u": account.public_id, "t": template},
            )
            return [tuple(row.split("|", 1)) for row in rows or []]

        purchase_text = f"Purchase reward added: {format_inr_with_paise(reward)}"
        assert await messages(buyer, "PURCHASE_REWARD_ADDED") == [(purchase_text, purchase_text)]
        assert await messages(seller, "SALE_REWARD_ADDED") == [
            ("Sale reward added: ₹5.00", "Sale reward added: ₹5.00")
        ]
        assert await messages(buyer, "SALE_REWARD_ADDED") == []  # each to its own recipient
        assert await messages(seller, "PURCHASE_REWARD_ADDED") == []
        # A repeated delivery pass adds nothing; no message names a capacity figure.
        counts = await run_notifier(db_urls, RecordingSender())
        assert counts["notifications_created"] == 0
        for title, body in await messages(buyer, "PURCHASE_REWARD_ADDED"):
            assert "capacity" not in (title + body).lower()
