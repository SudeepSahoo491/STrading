"""Create the one-time Super Admin bootstrap token (owner D-011 as approved by D-082 item 7).

    STRADING_ENV=local STRADING_DATABASE_URL=<admin API database URL> \\
        python -m strading.tools.admin_bootstrap_token [--hours 2]

A deliberate operator action. Only the token's SHA-256 is stored; the token itself is printed
once, here, for the operator to paste into the admin web's first-run screen. It expires within
the given hours (at most 24) and is spent the moment a bootstrap starts. The tool refuses to run
once the Super Admin exists: bootstrap is then disabled for good.

In the cloud the token must be delivered to Secret Manager, never printed into logs. That
delivery arrives with the cloud setup (P12); until then the tool refuses to run outside local,
test and dev (fail closed).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Final

from strading.db.engine import Database
from strading.staff.auth import issue_bootstrap_token

ALLOWED_ENVIRONMENTS: Final = frozenset({"local", "test", "dev"})


async def create_token(database_url: str, hours: float) -> tuple[str, datetime]:
    db = Database(database_url, pool_size=1, max_overflow=0)
    now = datetime.now(UTC)
    try:
        async with db.transaction() as session:
            token = await issue_bootstrap_token(session, now=now, ttl=timedelta(hours=hours))
    finally:
        await db.dispose()
    return token, now + timedelta(hours=hours)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the one-time bootstrap token.")
    parser.add_argument("--hours", type=float, default=2.0, help="validity, at most 24 hours")
    args = parser.parse_args(argv)
    if os.environ.get("STRADING_ENV") not in ALLOWED_ENVIRONMENTS:
        sys.stderr.write(
            "Refusing to run: outside local/test/dev the token goes to Secret Manager (P12).\n"
        )
        return 2
    url = os.environ.get("STRADING_DATABASE_URL")
    if not url:
        sys.stderr.write("STRADING_DATABASE_URL is required.\n")
        return 2
    if not 0 < args.hours <= 24:
        sys.stderr.write("A bootstrap token lives more than 0 and at most 24 hours.\n")
        return 2
    try:
        token, expires = asyncio.run(create_token(url, args.hours))
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    sys.stdout.write(
        "One-time Super Admin bootstrap token (shown once; spent when a bootstrap starts):\n"
        f"{token}\nExpires at {expires.isoformat()}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
