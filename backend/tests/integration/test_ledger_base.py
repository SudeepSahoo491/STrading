"""Generic append-only ledger base: entries, reversals, derived balances, concurrency.

A probe ledger is built with exactly the helpers later phases use in their migrations
(``append_only_guard``, ``append_only_grants``, ``balance_view``).
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import BigInteger, String, insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from strading.db.ledger import LedgerEntryMixin, LedgerError, reverse_entry
from strading.db.sql_helpers import append_only_grants, append_only_guard, balance_view
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import (
    PERMISSION_DENIED,
    RAISE_EXCEPTION,
    database,
    execute,
    expect_sqlstate,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

TABLE = "ledger.probe_entries"
VIEW = "ledger.probe_balances"


class ProbeBase(DeclarativeBase):
    pass


class ProbeEntry(ProbeBase, LedgerEntryMixin):
    __tablename__ = "probe_entries"
    __table_args__ = {"schema": "ledger"}  # noqa: RUF012 - SQLAlchemy declarative attribute

    owner_id: Mapped[str] = mapped_column(String(32))
    amount_paise: Mapped[int] = mapped_column(BigInteger)


@pytest.fixture
async def probe_ledger(db_urls: DbUrls) -> DbUrls:
    async with database(db_urls.migrator) as db, db.engine.begin() as connection:
        await connection.run_sync(ProbeBase.metadata.create_all)
    for statement in (
        *append_only_guard(TABLE),
        *append_only_grants(TABLE),
        balance_view(VIEW, TABLE, group_by="owner_id", amount_column="amount_paise"),
        f"GRANT SELECT ON {VIEW} TO strading_app, strading_admin, strading_readonly",
    ):
        await execute(db_urls.migrator, statement)
    return db_urls


async def _post(url: str, owner: str, amount: int) -> uuid.UUID:
    entry_id = uuid.uuid4()
    async with database(url) as db, db.transaction() as session:
        await session.execute(
            insert(ProbeEntry).values(id=entry_id, owner_id=owner, amount_paise=amount)
        )
    return entry_id


async def _balances(url: str) -> dict[str, tuple[int, int]]:
    rows = await execute(url, f"SELECT owner_id, balance, entry_count FROM {VIEW}")
    return {owner: (int(balance), int(count)) for owner, balance, count in rows}


async def test_balances_are_derived_from_entries(probe_ledger: DbUrls) -> None:
    await _post(probe_ledger.app, "USR-A", 12_900)
    await _post(probe_ledger.app, "USR-A", 4_840)
    await _post(probe_ledger.app, "USR-B", 500)

    assert await _balances(probe_ledger.app) == {"USR-A": (17_740, 2), "USR-B": (500, 1)}


async def test_reversal_is_a_new_negated_entry(probe_ledger: DbUrls) -> None:
    original = await _post(probe_ledger.app, "USR-A", 12_900)
    async with database(probe_ledger.app) as db, db.transaction() as session:
        reversal = await reverse_entry(session, ProbeEntry, original, reason="refund REF-1")

    rows = await execute(
        probe_ledger.app,
        f"SELECT id, amount_paise, reversal_of, reason FROM {TABLE} ORDER BY created_at, id",
    )
    assert (original, 12_900, None, None) in rows
    assert (reversal, -12_900, original, "refund REF-1") in rows
    assert await _balances(probe_ledger.app) == {"USR-A": (0, 2)}


async def test_an_entry_can_be_reversed_only_once(probe_ledger: DbUrls) -> None:
    original = await _post(probe_ledger.app, "USR-A", 1_000)
    async with database(probe_ledger.app) as db:
        async with db.transaction() as session:
            reversal = await reverse_entry(session, ProbeEntry, original, reason="first")
        async with db.transaction() as session:
            with pytest.raises(LedgerError, match="already been reversed"):
                await reverse_entry(session, ProbeEntry, original, reason="second")
        async with db.transaction() as session:
            with pytest.raises(LedgerError, match="cannot itself be reversed"):
                await reverse_entry(session, ProbeEntry, reversal, reason="undo")
        async with db.transaction() as session:
            with pytest.raises(LedgerError, match="needs a reason"):
                await reverse_entry(session, ProbeEntry, original, reason=" ")


async def test_concurrent_reversals_produce_exactly_one(probe_ledger: DbUrls) -> None:
    original = await _post(probe_ledger.app, "USR-A", 2_000)
    async with database(probe_ledger.app, pool_size=6) as db:

        async def attempt(n: int) -> bool:
            try:
                async with db.transaction() as session:
                    await reverse_entry(session, ProbeEntry, original, reason=f"race {n}")
            except LedgerError:
                return False
            return True

        outcomes = await asyncio.gather(*(attempt(n) for n in range(6)))
    assert outcomes.count(True) == 1
    assert await _balances(probe_ledger.app) == {"USR-A": (0, 2)}


async def test_ledger_rows_are_immutable_for_everyone(probe_ledger: DbUrls) -> None:
    await _post(probe_ledger.app, "USR-A", 1_000)
    for url in (probe_ledger.app, probe_ledger.admin):
        await expect_sqlstate(url, f"UPDATE {TABLE} SET amount_paise = 1", PERMISSION_DENIED)
        await expect_sqlstate(url, f"DELETE FROM {TABLE}", PERMISSION_DENIED)
    await expect_sqlstate(
        probe_ledger.migrator, f"UPDATE {TABLE} SET amount_paise = 1", RAISE_EXCEPTION
    )
    await expect_sqlstate(probe_ledger.migrator, f"DELETE FROM {TABLE}", RAISE_EXCEPTION)
    await expect_sqlstate(
        probe_ledger.readonly,
        f"INSERT INTO {TABLE} (id, owner_id, amount_paise) VALUES (gen_random_uuid(), 'x', 1)",
        PERMISSION_DENIED,
    )
