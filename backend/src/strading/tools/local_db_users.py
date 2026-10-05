"""Create local-only login users for the NOLOGIN group roles (development and tests only).

    STRADING_ENV=local STRADING_MIGRATION_DATABASE_URL=... python -m strading.tools.local_db_users

Local PostgreSQL uses trust auth inside the private compose network, so these users have no
password. Cloud environments never use this: they grant the group roles to IAM database
users (D-022, P12). The tool refuses to run unless STRADING_ENV is ``local`` or ``test``.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from strading.db import roles

LOCAL_USERS: Final = {
    "strading_api": roles.APP,
    # P10: the admin API logs in with the staff role (a member of the admin role, migration
    # 0014), the only role that reads the staff identity tables.
    "strading_admin_api": roles.STAFF,
    "strading_reporting": roles.READONLY,
    "strading_media_worker": roles.MEDIA,  # P4 media-processor (D-034)
    # P6 order jobs (expiry, evidence acceptance, timers, verification): the admin role holds
    # the finalization grants, as P5 anticipated.
    "strading_order_jobs": roles.ADMIN,
}
ALLOWED_ENVIRONMENTS: Final = frozenset({"local", "test"})
_ROLE_NAME = re.compile(r"^strading_[a-z_]{2,40}$")


async def create_local_users(migration_url: str) -> list[str]:
    engine = create_async_engine(migration_url, poolclass=NullPool)
    created: list[str] = []
    try:
        async with engine.begin() as connection:
            for user, group in LOCAL_USERS.items():
                # PostgreSQL cannot bind role names as parameters. Both names are module
                # constants, re-validated here, and never come from user input, so the semgrep
                # rule avoid-sqlalchemy-text is suppressed for these statements.
                if not (_ROLE_NAME.fullmatch(user) and _ROLE_NAME.fullmatch(group)):
                    raise ValueError("Invalid role name.")
                found = await connection.execute(
                    text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": user}
                )
                if found.first() is None:
                    statement = f"CREATE ROLE {user} LOGIN IN ROLE {group}"
                    created.append(user)
                else:
                    # An existing login gains its current group (idempotent), so a local
                    # database created before P10 gives the admin API the staff role.
                    statement = f"GRANT {group} TO {user}"
                # nosemgrep
                ddl = text(statement)
                await connection.execute(ddl)
    finally:
        await engine.dispose()
    return created


def main() -> int:
    if os.environ.get("STRADING_ENV") not in ALLOWED_ENVIRONMENTS:
        sys.stderr.write("Refusing to run: STRADING_ENV must be 'local' or 'test'.\n")
        return 2
    url = os.environ.get("STRADING_MIGRATION_DATABASE_URL")
    if not url:
        sys.stderr.write("STRADING_MIGRATION_DATABASE_URL is required.\n")
        return 2
    created = asyncio.run(create_local_users(url))
    sys.stdout.write(f"Local database users ready (created: {', '.join(created) or 'none'}).\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
