"""Audit log: masking, correlation IDs, forged chain fields, tamper detection, concurrency."""

from __future__ import annotations

import asyncio

import pytest

from strading.audit.verify import verify_audit_chain
from strading.audit.writer import Actor, record_audit
from strading.core.request_context import correlation_scope
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

# Seeded by migrations: two flags and the capacity model (0004), the declaration policy (0006),
# the listing price rules, discovery price bands and licence types (0007), and the nine P6
# policies and the upload, listing step-up, preview and reserved-username policies (0008), and
# the referral commission policy and the first-1000 campaign (0009), and the behaviour
# recovery, referral accountability and fraud risk policies (0010), upload rules version 2
# (0011) and referral commission version 2 without the delay (0012, D-080), and the bonus and
# milestone terms change (0028, D-124).
SEED_ROWS = 28


async def _verify(url: str) -> tuple[bool, int, int | None, str | None]:
    async with database(url) as db, db.transaction() as session:
        result = await verify_audit_chain(session)
    return result.ok, result.rows_checked, result.first_bad_position, result.problem


async def test_snapshots_are_masked_and_carry_the_correlation_id(db_urls: DbUrls) -> None:
    async with database(db_urls.app) as db:
        with correlation_scope() as correlation_id:
            async with db.transaction() as session:
                await record_audit(
                    session,
                    actor=Actor("USER", "USR-TEST"),
                    action="profile.update",
                    resource_type="user",
                    resource_id="USR-TEST",
                    before={"phone": "+919876543210", "otp": "482913"},
                    after={"phone": "+919812345678", "display_name": "Asha"},
                    reason="user request",
                )
    rows = await execute(
        db_urls.readonly,
        "SELECT before_snapshot, after_snapshot, request_id FROM audit.audit_logs "
        "WHERE action = 'profile.update'",
    )
    before, after, request_id = rows[0]
    assert before == {"phone": "********3210", "otp": "[REDACTED]"}
    assert after == {"phone": "********5678", "display_name": "Asha"}
    assert request_id == correlation_id
    assert correlation_id.startswith("JOB-")


async def test_writers_cannot_forge_chain_fields(db_urls: DbUrls) -> None:
    await execute(
        db_urls.admin,
        "INSERT INTO audit.audit_logs (actor_type, action, resource_type, chain_position, "
        "prev_hash, row_hash, created_at) VALUES ('ADMIN', 'forge', 'probe', 999, "
        "repeat('a', 64), repeat('b', 64), '2000-01-01')",
    )
    row = (
        await execute(
            db_urls.readonly,
            "SELECT chain_position, prev_hash = repeat('a', 64), row_hash = repeat('b', 64), "
            "created_at > '2020-01-01' FROM audit.audit_logs WHERE action = 'forge'",
        )
    )[0]
    assert row == (SEED_ROWS + 1, False, False, True)
    assert (await _verify(db_urls.admin))[0]


async def test_in_place_edit_is_detected(db_urls: DbUrls) -> None:
    # A superuser bypassing every trigger (session_replication_role) edits one row.
    await execute(
        db_urls.migrator,
        "DO $$ BEGIN SET LOCAL session_replication_role = replica; "
        "UPDATE audit.audit_logs SET reason = 'tampered' WHERE chain_position = 2; END $$",
    )
    assert await _verify(db_urls.admin) == (False, 1, 2, "content altered")


async def test_deleted_middle_row_is_detected(db_urls: DbUrls) -> None:
    await execute(
        db_urls.migrator,
        "DO $$ BEGIN SET LOCAL session_replication_role = replica; "
        "DELETE FROM audit.audit_logs WHERE chain_position = 2; END $$",
    )
    assert await _verify(db_urls.admin) == (False, 1, 2, "missing row")


async def test_rehashed_row_still_breaks_the_next_link(db_urls: DbUrls) -> None:
    # Even recomputing the edited row's own hash leaves the next row's prev_hash stale.
    await execute(
        db_urls.migrator,
        "DO $$ BEGIN SET LOCAL session_replication_role = replica; "
        "UPDATE audit.audit_logs SET reason = 'tampered' WHERE chain_position = 2; "
        "UPDATE audit.audit_logs SET row_hash = audit.compute_row_hash(prev_hash, "
        "chain_position, id, created_at, actor_type, actor_id, action, resource_type, "
        "resource_id, before_snapshot, after_snapshot, reason, request_id, ip_coarse, "
        "user_agent_hash) WHERE chain_position = 2; END $$",
    )
    assert await _verify(db_urls.admin) == (False, 2, 3, "broken link")


async def test_concurrent_writers_produce_one_contiguous_chain(db_urls: DbUrls) -> None:
    writers = 25

    async with database(db_urls.app, pool_size=writers) as db:

        async def write(n: int) -> None:
            async with db.transaction() as session:
                await record_audit(
                    session, actor=Actor.system("race"), action=f"race.{n}", resource_type="race"
                )
                await asyncio.sleep(0.01)  # hold the transaction open to force contention

        await asyncio.gather(*(write(n) for n in range(writers)))

    positions = await execute(
        db_urls.readonly, "SELECT chain_position FROM audit.audit_logs ORDER BY 1"
    )
    assert [p[0] for p in positions] == list(range(1, SEED_ROWS + writers + 1))
    ok, checked, _, _ = await _verify(db_urls.admin)
    assert ok
    assert checked == SEED_ROWS + writers
