"""The cloud database users get exactly their group roles (D-022, D-127)."""

from __future__ import annotations

import pytest

from strading.db import roles
from strading.db.engine import CloudSqlConnections
from strading.tools.cloud_db_users import grant_roles, grants, iam_user
from tests.integration.conftest import DbUrls
from tests.integration.db_helpers import database, execute

pytestmark = [pytest.mark.integration, pytest.mark.anyio]
PROJECT = "strading-dev-uniqueid"


def test_iam_user_names_and_role_mapping() -> None:
    assert iam_user("strading-api", PROJECT) == "strading-api@strading-dev-uniqueid.iam"
    assert dict(grants(PROJECT)) == {
        "strading-api@strading-dev-uniqueid.iam": roles.APP,
        "strading-admin-api@strading-dev-uniqueid.iam": roles.STAFF,
        "strading-jobs@strading-dev-uniqueid.iam": roles.ADMIN,
        "strading-media@strading-dev-uniqueid.iam": roles.MEDIA,
    }
    with pytest.raises(ValueError, match="project"):
        grants('x"; DROP ROLE strading_app; --')


def test_service_urls_never_carry_a_password() -> None:
    CloudSqlConnections(
        "postgresql+asyncpg://api%40p-12345.iam@/strading", "p-12345:asia-south1:db"
    )
    CloudSqlConnections("postgresql+asyncpg://postgres:pw@/strading", "p-12345:asia-south1:db")
    with pytest.raises(ValueError, match="IAM users have no password"):
        CloudSqlConnections("postgresql+asyncpg://api%40p-12345.iam:pw@/strading", "p:r:i")
    with pytest.raises(ValueError, match="IAM users have no password"):
        CloudSqlConnections("postgresql+asyncpg://postgres@/strading", "p:r:i")


async def test_grants_are_idempotent_and_need_the_iam_users(db_urls: DbUrls) -> None:
    async with database(db_urls.migrator) as db:
        with pytest.raises(RuntimeError, match="missing"):
            await grant_roles(db, PROJECT)
        for user, _ in grants(PROJECT):
            await execute(db_urls.migrator, f'CREATE ROLE "{user}" LOGIN')
        for _ in range(2):
            assert len(await grant_roles(db, PROJECT)) == 4
    member = await execute(
        db_urls.migrator,
        "SELECT pg_has_role(:u, :g, 'MEMBER')",
        {"u": "strading-media@strading-dev-uniqueid.iam", "g": roles.MEDIA},
    )
    assert member[0][0] is True
