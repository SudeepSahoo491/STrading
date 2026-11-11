"""Create the one-time Super Admin bootstrap token (owner D-011 as approved by D-082 item 7).

    STRADING_ENV=local STRADING_DATABASE_URL=<admin API database URL> \\
        python -m strading.tools.admin_bootstrap_token [--hours 2]

A deliberate operator action. Only the token's SHA-256 is stored; the token itself is printed
once, here, for the operator to paste into the admin first-run screen. It expires within the
given hours (at most 24) and is spent the moment a bootstrap starts. The tool refuses to run once
the Super Admin exists: bootstrap is then disabled for good.

**In the cloud (D-127)** the token is never printed, so it never reaches the job's logs:

    python -m strading.tools.admin_bootstrap_token --hours 1 \\
        --to-secret projects/<project>/secrets/admin-bootstrap-token

writes it as a new version of a dedicated Secret Manager secret (CMEK; only the migration job may
add a version, only the project owner may read it) and prints only the version name and the
expiry. The owner reads it in their own terminal, uses it once, and the version is destroyed.
The database is reached through the Cloud SQL connector (``STRADING_CLOUDSQL_INSTANCE``).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import os
import re
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from strading.db.engine import Database
from strading.staff.auth import issue_bootstrap_token

ALLOWED_ENVIRONMENTS: Final = frozenset({"local", "test", "dev"})
SECRET_ENVIRONMENTS: Final = frozenset({"dev", "staging"})
_SECRET_NAME = re.compile(r"^projects/[a-z][a-z0-9-]{4,28}[a-z0-9]/secrets/admin-bootstrap-token$")

# (url, json body) -> (status, json response); replaced in tests.
Poster = Callable[[str, dict[str, Any]], tuple[int, dict[str, Any]]]


async def create_token(
    database_url: str, hours: float, *, cloudsql_instance: str | None = None
) -> tuple[str, datetime]:
    db = Database(database_url, pool_size=1, max_overflow=0, cloudsql_instance=cloudsql_instance)
    now = datetime.now(UTC)
    try:
        async with db.transaction() as session:
            token = await issue_bootstrap_token(session, now=now, ttl=timedelta(hours=hours))
    finally:
        await db.dispose()
    return token, now + timedelta(hours=hours)


def _google_poster() -> Poster:
    import google.auth  # noqa: PLC0415 - cloud only
    from google.auth.transport.requests import AuthorizedSession  # noqa: PLC0415

    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    session = AuthorizedSession(credentials)  # type: ignore[no-untyped-call]

    def post(url: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        response = session.post(url, json=body, timeout=30)
        try:
            data = response.json()
        except ValueError:
            data = {}
        return int(response.status_code), data if isinstance(data, dict) else {}

    return post


def store_in_secret(secret: str, token: str, post: Poster | None = None) -> str:
    """Add ``token`` as a new version of ``secret``; returns the version name only."""
    if not _SECRET_NAME.fullmatch(secret):
        raise ValueError("Not the bootstrap token secret.")
    url = f"https://secretmanager.googleapis.com/v1/{secret}:addVersion"
    data = base64.b64encode(token.encode("ascii")).decode("ascii")
    status, body = (post or _google_poster())(url, {"payload": {"data": data}})
    if status != 200 or "name" not in body:
        raise RuntimeError(f"Secret Manager refused the new version (HTTP {status}).")
    return str(body["name"])


def _refusal(to_secret: str | None, hours: float, url: str | None) -> str | None:
    """Why the tool must not run here, or ``None``."""
    environment = os.environ.get("STRADING_ENV")
    if to_secret is None and environment not in ALLOWED_ENVIRONMENTS:
        return "Refusing to run: outside local/test/dev use --to-secret."
    if to_secret is not None and environment not in SECRET_ENVIRONMENTS:
        return "Refusing to run: --to-secret is for the cloud environments."
    if to_secret is not None and not _SECRET_NAME.fullmatch(to_secret):
        return "Refusing to run: that is not the bootstrap token secret."
    if not url:
        return "STRADING_DATABASE_URL is required."
    if not 0 < hours <= 24:
        return "A bootstrap token lives more than 0 and at most 24 hours."
    return None


def main(argv: list[str] | None = None, *, post: Poster | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the one-time bootstrap token.")
    parser.add_argument("--hours", type=float, default=2.0, help="validity, at most 24 hours")
    parser.add_argument("--to-secret", help="projects/<project>/secrets/admin-bootstrap-token")
    args = parser.parse_args(argv)
    url = os.environ.get("STRADING_DATABASE_URL") or os.environ.get(
        "STRADING_MIGRATION_DATABASE_URL"
    )
    if (refusal := _refusal(args.to_secret, args.hours, url)) is not None or url is None:
        sys.stderr.write(f"{refusal}\n")
        return 2
    try:
        token, expires = asyncio.run(
            create_token(
                url, args.hours, cloudsql_instance=os.environ.get("STRADING_CLOUDSQL_INSTANCE")
            )
        )
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    if args.to_secret is not None:
        try:
            version = store_in_secret(args.to_secret, token, post)
        except (RuntimeError, ValueError) as exc:
            sys.stderr.write(f"{exc}\n")
            return 1
        finally:
            del token
        sys.stdout.write(
            f"Bootstrap token stored as {version} (never printed); "
            f"expires at {expires.isoformat()}.\n"
        )
        return 0
    sys.stdout.write(
        "One-time Super Admin bootstrap token (shown once; spent when a bootstrap starts):\n"
        f"{token}\nExpires at {expires.isoformat()}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
