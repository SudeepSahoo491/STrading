"""Grant the NOLOGIN group roles to the services' IAM database users (cloud; D-022, D-127).

    STRADING_ENV=dev STRADING_GCP_PROJECT_ID=... STRADING_MIGRATION_DATABASE_URL=... \\
        STRADING_CLOUDSQL_INSTANCE=... python -m strading.tools.cloud_db_users

The cloud counterpart of ``local_db_users``: every service logs in as its own service-account
identity with IAM database authentication (no password), and Terraform creates those IAM users.
This tool, run by the migration job after ``alembic upgrade head``, gives each one exactly the
group role it has locally. It is idempotent and refuses local and test environments.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from typing import Final

from sqlalchemy import text

from strading.db import roles
from strading.db.engine import Database

# The service account IDs (Terraform) and the group role of each service.
SERVICE_ROLES: Final = {
    "strading-api": roles.APP,
    "strading-admin-api": roles.STAFF,
    "strading-jobs": roles.ADMIN,
    "strading-media": roles.MEDIA,
}
CLOUD_ENVIRONMENTS: Final = frozenset({"dev", "staging", "prod"})
_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_ROLE_NAME = re.compile(r"^strading_[a-z_]{2,40}$")


def iam_user(service_account_id: str, project: str) -> str:
    """Cloud SQL's database user name for a service account (``.gserviceaccount.com`` dropped)."""
    return f"{service_account_id}@{project}.iam"


def grants(project: str) -> list[tuple[str, str]]:
    if not _PROJECT.fullmatch(project):
        raise ValueError("Invalid project ID.")
    return [(iam_user(account, project), group) for account, group in SERVICE_ROLES.items()]


async def grant_roles(db: Database, project: str) -> list[str]:
    granted = []
    async with db.transaction() as session:
        for user, group in grants(project):
            if not _ROLE_NAME.fullmatch(group):
                raise ValueError("Invalid role name.")
            exists = await session.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :u"), {"u": user}
            )
            if exists.first() is None:
                # Terraform creates the IAM users before the first migration job runs.
                raise RuntimeError(f"IAM database user missing: {user}")
            # Role names cannot be bound as parameters; both are validated constants above, and
            # the user name is double-quoted (it contains '@' and '.').
            statement = f'GRANT {group} TO "{user}"'  # nosec B608
            await session.execute(text(statement))  # nosemgrep
            granted.append(f"{group} -> {user}")
    return granted


def main() -> int:
    if os.environ.get("STRADING_ENV") not in CLOUD_ENVIRONMENTS:
        sys.stderr.write("Refusing to run: STRADING_ENV must be dev, staging or prod.\n")
        return 2
    project = os.environ.get("STRADING_GCP_PROJECT_ID", "")
    url = os.environ.get("STRADING_MIGRATION_DATABASE_URL")
    instance = os.environ.get("STRADING_CLOUDSQL_INSTANCE")
    if not url or not instance or not project:
        sys.stderr.write(
            "The migration URL, the Cloud SQL instance and the project are required.\n"
        )
        return 2

    async def run() -> list[str]:
        db = Database(url, pool_size=1, max_overflow=0, cloudsql_instance=instance)
        try:
            return await grant_roles(db, project)
        finally:
            await db.dispose()

    done = asyncio.run(run())
    sys.stdout.write(f"Granted: {', '.join(done)}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
