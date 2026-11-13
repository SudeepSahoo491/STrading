"""Property test (IMPLEMENTATION_PLAN P6 verification item 1; PDF §56): whatever sequence of
buyer, seller, job and staff actions an order goes through, **no licence, owned item, reward,
capacity lot, capacity consumption, payment, sale or completed settlement exists for any order
that is not ``COMPLETED``**, and every ``COMPLETED`` order has exactly one of each it needs.

The action sequences are drawn from seeded random generators, so a failure is reproducible
from the seed in the assertion message."""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from strading.auth.staff import StaffPrincipal
from strading.core.errors import AppError
from strading.payments import review
from tests.integration.auth_helpers import Account
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute
from tests.integration.order_helpers import (
    RUPEE,
    P6Env,
    create_order,
    listing_for_sale,
    order_row,
    owner_sql,
    p6_env,
    run_jobs,
    submit_evidence,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

PRICE = 2129 * RUPEE
# D-080 item 1: SUPER_ADMIN decides; ADMIN has no permission yet.
SUPER = StaffPrincipal("ADM-SUPER0000001", frozenset({"SUPER_ADMIN"}))
ADMIN = StaffPrincipal("ADM-ADMIN0000001", frozenset({"ADMIN"}))
SEEDS = (11, 23, 37)
ORDERS_PER_SEED = 3
MAX_STEPS = 6

# Rows that only finalization may write, keyed by the order they belong to.
_FINALIZED_ONLY = (
    ("licence", "SELECT original_order_id FROM core.licenses"),
    ("licence transfer", "SELECT order_id FROM core.licence_transfer_events"),
    ("owned item", "SELECT order_id FROM core.owned_items"),
    ("payment", "SELECT order_id FROM core.payments"),
    ("reward", "SELECT source_order_id FROM ledger.reward_ledger"),
    ("capacity lot", "SELECT source_order_id FROM ledger.resale_capacity_lots"),
    ("capacity consumption", "SELECT sale_order_id FROM ledger.resale_capacity_consumptions"),
    ("sale", "SELECT sale_order_id FROM core.listings"),
    ("completed settlement", "SELECT order_id FROM ledger.settlements WHERE status = 'COMPLETED'"),
)


async def _assert_invariant(env: P6Env, context: str) -> None:
    for label, source in _FINALIZED_ONLY:
        leaks = await execute(
            env.db_urls.migrator,
            f"SELECT o.public_id, o.status FROM core.orders o WHERE o.status <> 'COMPLETED' "
            f"AND o.id IN ({source})",
            {},
        )
        assert leaks == [], f"{label} exists for a non-completed order ({context}): {leaks}"
    # Every completed P6 order (the fixtures' stub orders have no settlement) is whole.
    incomplete = await execute(
        env.db_urls.migrator,
        "SELECT o.public_id FROM core.orders o JOIN ledger.settlements s ON s.order_id = o.id "
        "WHERE o.status = 'COMPLETED' AND ("
        "s.status <> 'COMPLETED' "
        "OR (SELECT count(*) FROM core.payments p WHERE p.order_id = o.id) <> 1 "
        "OR (SELECT count(*) FROM core.owned_items i WHERE i.order_id = o.id) <> 1 "
        "OR (SELECT count(*) FROM core.licenses l WHERE l.original_order_id = o.id) <> 1 "
        "OR NOT EXISTS (SELECT 1 FROM core.listings x WHERE x.sale_order_id = o.id "
        "AND x.status = 'SOLD'))",
        {},
    )
    assert incomplete == [], f"a completed order is missing a record ({context}): {incomplete}"


class _Walk:
    """One order's random walk through the actions its current state allows."""

    def __init__(self, env: P6Env, rng: random.Random, seller: Account, buyer: Account) -> None:
        self.env = env
        self.rng = rng
        self.seller = seller
        self.buyer = buyer
        self.utr = "4" + "".join(rng.choice("0123456789") for _ in range(11))
        self.order_id = ""
        self.log: list[str] = []
        self.visited: set[str] = set()

    async def start(self) -> None:
        listing = await listing_for_sale(self.env, self.seller)
        self.order_id = str((await create_order(self.env, self.buyer, listing))["order_id"])

    async def status(self) -> str:
        return str((await order_row(self.env, self.order_id))["status"])

    async def _staff(self, call: Callable[[Any], Awaitable[object]]) -> None:
        try:
            async with database(self.env.db_urls.admin) as admin, admin.transaction() as session:
                await call(session)
        except AppError as exc:  # a refused staff action is a valid outcome, not a failure
            self.log.append(f"refused:{exc.code}")

    # --- actions ---------------------------------------------------------------------------
    async def cancel(self) -> None:
        await self.env.api.cancel(self.buyer, self.order_id)

    async def expire(self) -> None:
        row = await order_row(self.env, self.order_id)
        await owner_sql(
            self.env.db_urls,
            "UPDATE core.orders SET locked_at = now() - interval '31 minutes', "
            "lock_expires_at = now() - interval '2 minutes' WHERE id = :o",
            {"o": row["id"]},
        )
        await run_jobs(self.env.db_urls)

    async def buyer_evidence(self) -> None:
        await submit_evidence(
            self.env, self.buyer, self.order_id, "BUYER", amount_paise=PRICE, utr=self.utr
        )

    async def seller_evidence(self) -> None:
        await submit_evidence(
            self.env, self.seller, self.order_id, "SELLER", amount_paise=PRICE, utr=self.utr
        )

    async def seller_evidence_mismatch(self) -> None:
        await submit_evidence(
            self.env, self.seller, self.order_id, "SELLER", amount_paise=PRICE - RUPEE, utr=self.utr
        )

    async def not_received(self) -> None:
        await self.env.api.post(
            f"/v1/orders/{self.order_id}/payment-not-received", self.seller, {"note": "none"}
        )

    async def timer(self) -> None:
        row = await order_row(self.env, self.order_id)
        await owner_sql(
            self.env.db_urls,
            # 17 h: past the 12-hour step and inside the late window (D-119), so the walk can
            # still send seller evidence afterwards.
            "UPDATE core.orders SET seller_evidence_clock_started_at = now() - interval '17 hours',"
            " buyer_evidence_accepted_at = now() - interval '17 hours' WHERE id = :o",
            {"o": row["id"]},
        )
        await run_jobs(self.env.db_urls)

    async def approve(self) -> None:
        await self._staff(
            lambda s: review.approve_payment(
                s,
                SUPER,
                order_public_id=self.order_id,
                amount_received_paise=self.rng.choice((PRICE, PRICE - RUPEE, PRICE + RUPEE)),
                reason="property test",
            )
        )

    async def reject(self) -> None:
        await self._staff(
            lambda s: review.reject_payment(
                s, SUPER, order_public_id=self.order_id, reason="property test"
            )
        )

    async def staff_cancel(self) -> None:
        await self._staff(
            lambda s: review.cancel_order(
                s,
                SUPER,
                order_public_id=self.order_id,
                reason_code="SELLER_EVIDENCE_MISSING",
                reason="property test",
            )
        )

    async def request_evidence(self) -> None:
        await self._staff(
            lambda s: review.request_additional_evidence(
                s, SUPER, order_public_id=self.order_id, party="SELLER", note="property test"
            )
        )

    async def freeze(self) -> None:
        await self._staff(
            lambda s: review.freeze_order(
                s, SUPER, order_public_id=self.order_id, reason="property test"
            )
        )

    async def unfreeze(self) -> None:
        await self._staff(
            lambda s: review.unfreeze_order(
                s, SUPER, order_public_id=self.order_id, reason="property test"
            )
        )

    async def verify(self) -> None:
        await run_jobs(self.env.db_urls)

    async def ask_for_help(self) -> None:
        # D-068: only an explicit request moves a held order to staff review.
        await self.env.api.post(f"/v1/orders/{self.order_id}/verification/request", self.buyer)
        await run_jobs(self.env.db_urls)

    def choices(self, status: str) -> list[Callable[[], Awaitable[None]]]:
        by_status: dict[str, list[Callable[[], Awaitable[None]]]] = {
            # Weighted towards evidence, so most walks reach the seller and verification.
            "AWAITING_BUYER_EVIDENCE": [self.cancel, self.expire, *[self.buyer_evidence] * 4],
            "AWAITING_SELLER_EVIDENCE": [
                self.seller_evidence,
                self.seller_evidence_mismatch,
                self.not_received,
                self.timer,
                self.staff_cancel,
                self.freeze,
            ],
            # A held order (D-068) mostly gets a help request, so review is reached.
            "VERIFYING": [self.verify, self.freeze, *[self.ask_for_help] * 6],
            "UNDER_REVIEW": [
                self.approve,
                self.reject,
                self.staff_cancel,
                self.request_evidence,
                self.freeze,
            ],
            "FROZEN": [self.unfreeze, self.reject],
        }
        return by_status.get(status, [])

    async def step(self) -> bool:
        options = self.choices(await self.status())
        if not options:
            return False  # a terminal state
        action = self.rng.choice(options)
        self.log.append(action.__name__)
        await action()
        self.visited.add(await self.status())
        return True


async def test_nothing_is_finalized_for_an_order_that_is_not_completed(db_urls: DbUrls) -> None:
    async with p6_env(db_urls) as env:
        visited: set[str] = set()
        logs: list[list[str]] = []
        for seed in SEEDS:
            rng = random.Random(seed)  # noqa: S311 - reproducible test sequences, not security
            walks = []
            for n in range(ORDERS_PER_SEED):
                seller = await env.member(f"ps{seed}s{n}")
                buyer = await env.member(f"ps{seed}b{n}")
                walk = _Walk(env, rng, seller, buyer)
                await walk.start()
                walks.append(walk)
            for _ in range(MAX_STEPS):
                for walk in walks:
                    if await walk.step():
                        await _assert_invariant(env, f"seed {seed}: {walk.log}")
            for walk in walks:
                visited |= walk.visited
                logs.append(walk.log)
        await _assert_invariant(env, "final")
        # The walks must pass through finalized and post-evidence unfinalized states to mean
        # anything (the seeds are fixed, so this is deterministic).
        assert "COMPLETED" in visited, visited
        assert "UNDER_REVIEW" in visited, (sorted(visited), logs)
