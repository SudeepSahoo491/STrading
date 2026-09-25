"""SQL building blocks shared by migrations (and the tests that exercise them).

Migrations call these helpers, so **never change the SQL an existing helper emits**: that
would silently change historical migrations. Add a new helper instead.

All identifiers passed here are code constants (table names written in migrations), never
user input. They are still validated against a strict pattern before interpolation.
"""

from __future__ import annotations

import re

from strading.db import roles

_QUALIFIED = re.compile(r"^[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,62}$")
_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


def _qualified(name: str) -> str:
    if not _QUALIFIED.fullmatch(name):
        raise ValueError(f"Not a schema-qualified identifier: {name!r}")
    return name


def _ident(name: str) -> str:
    if not _IDENT.fullmatch(name):
        raise ValueError(f"Not a plain identifier: {name!r}")
    return name


def append_only_guard(table: str) -> list[str]:
    """Triggers that reject UPDATE, DELETE and TRUNCATE on ``table`` for every role,
    including its owner (D-008 second line of defence; the first is GRANTs)."""
    qualified = _qualified(table)
    short = qualified.replace(".", "_")
    return [
        f"CREATE TRIGGER trg_{short}_no_update_delete BEFORE UPDATE OR DELETE ON {qualified} "
        "FOR EACH ROW EXECUTE FUNCTION ops.forbid_mutation()",
        f"CREATE TRIGGER trg_{short}_no_truncate BEFORE TRUNCATE ON {qualified} "
        "FOR EACH STATEMENT EXECUTE FUNCTION ops.forbid_mutation()",
    ]


def append_only_grants(table: str) -> list[str]:
    """Writers may only INSERT and SELECT; reporting may only SELECT (D-008)."""
    qualified = _qualified(table)
    return [
        f"REVOKE ALL ON {qualified} FROM PUBLIC",
        f"GRANT SELECT, INSERT ON {qualified} TO {roles.APP}, {roles.ADMIN}",
        f"GRANT SELECT ON {qualified} TO {roles.READONLY}",
    ]


def owned_by_migrator(kind: str, name: str) -> str:
    """Transfer ownership to the NOLOGIN migrator role, so no login ever owns objects."""
    if kind not in {"TABLE", "VIEW", "FUNCTION", "SEQUENCE"}:
        raise ValueError(f"Unsupported object kind: {kind!r}")
    target = name if kind == "FUNCTION" else _qualified(name)
    return f"ALTER {kind} {target} OWNER TO {roles.MIGRATOR}"


def balance_view(view: str, table: str, *, group_by: str, amount_column: str) -> str:
    """Derived balance (D-008): ``SUM(amount)`` per owner over an append-only ledger.
    Reversals and adjustments are ordinary signed entries, so the sum is always correct."""
    # Identifiers are validated above; no user input ever reaches this SQL.
    return (
        f"CREATE VIEW {_qualified(view)} AS "  # noqa: S608  # nosec B608 - validated identifiers
        f"SELECT {_ident(group_by)}, SUM({_ident(amount_column)})::bigint AS balance, "
        f"COUNT(*) AS entry_count FROM {_qualified(table)} GROUP BY {_ident(group_by)}"
    )
