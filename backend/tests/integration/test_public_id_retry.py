"""B8 (D-046): a public-ID collision is retried once; other violations propagate."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from strading.core.ids import new_public_id, uuid7
from strading.db.models.identity import User
from strading.db.public_ids import insert_with_public_id
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _user(public_id: str, username: str, phone_hash: bytes):  # type: ignore[no-untyped-def]
    return pg_insert(User).values(
        id=uuid7(),
        public_id=public_id,
        username=username,
        phone_encrypted=b"\x00",
        phone_key_version=1,
        phone_lookup_hash=phone_hash,
        phone_hmac_key_version=1,
        phone_last4="1234",
    )


def _ids(*values: str) -> Iterator[str]:
    yield from values
    while True:
        yield new_public_id("USR")


async def test_a_collision_is_retried_with_a_new_id(db_urls: DbUrls) -> None:
    taken = new_public_id("USR")
    async with database(db_urls.app) as db:
        async with db.transaction() as session:
            await session.execute(_user(taken, "first", b"\x01"))
        ids = _ids(taken)
        async with db.transaction() as session:
            stored = await insert_with_public_id(
                session,
                "USR",
                lambda pid: _user(pid, "second", b"\x02"),
                constraint="uq_users_public_id",
                new_id=lambda _prefix: next(ids),
            )
    assert stored != taken
    rows = await execute(db_urls.migrator, "SELECT count(*) FROM core.users")
    assert rows == [(2,)]


async def test_other_violations_and_repeated_collisions_propagate(db_urls: DbUrls) -> None:
    taken = new_public_id("USR")
    async with database(db_urls.app) as db:
        async with db.transaction() as session:
            await session.execute(_user(taken, "first", b"\x01"))
        with pytest.raises(IntegrityError) as username_clash:
            async with db.transaction() as session:
                await insert_with_public_id(
                    session,
                    "USR",
                    lambda pid: _user(pid, "FIRST", b"\x03"),
                    constraint="uq_users_public_id",
                )
        assert "uq_users_username" in str(username_clash.value)
        with pytest.raises(IntegrityError):
            async with db.transaction() as session:
                await insert_with_public_id(
                    session,
                    "USR",
                    lambda pid: _user(pid, "third", b"\x04"),
                    constraint="uq_users_public_id",
                    new_id=lambda _prefix: taken,  # every attempt collides
                )
