"""Roles, schemas and the shared append-only guard (D-008, D-025, D-041).

Creates the NOLOGIN group roles (cluster-wide, created only if missing), the four schemas
owned by ``strading_migrator``, and ``ops.forbid_mutation()`` used by every append-only table.

Downgrade drops the schemas but deliberately keeps the roles: roles are cluster-level objects
that other databases or login users may still reference.

Revision ID: 0001_roles_and_schemas
Revises:
Create Date: 2026-09-26
"""

from collections.abc import Sequence

from alembic import op

from strading.db import roles
from strading.db.sql_helpers import owned_by_migrator

revision: str = "0001_roles_and_schemas"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for role in roles.ALL_ROLES:
        op.execute(
            "DO $$ BEGIN "  # nosec B608 - constant identifiers only, no user input
            f"IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN "
            f"CREATE ROLE {role} NOLOGIN; END IF; END $$"
        )
    # The migration login must be able to hand objects over to the migrator role.
    op.execute(f"GRANT {roles.MIGRATOR} TO CURRENT_USER")
    op.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")

    for schema in roles.SCHEMAS:
        op.execute(f"CREATE SCHEMA {schema} AUTHORIZATION {roles.MIGRATOR}")
        op.execute(f"REVOKE ALL ON SCHEMA {schema} FROM PUBLIC")
        op.execute(
            f"GRANT USAGE ON SCHEMA {schema} TO {roles.APP}, {roles.ADMIN}, {roles.READONLY}"
        )

    op.execute(
        "CREATE FUNCTION ops.forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN RAISE EXCEPTION 'append-only table %.%: % is not allowed', "
        "TG_TABLE_SCHEMA, TG_TABLE_NAME, TG_OP USING ERRCODE = 'P0001'; END $$"
    )
    op.execute(owned_by_migrator("FUNCTION", "ops.forbid_mutation()"))


def downgrade() -> None:
    for schema in reversed(roles.SCHEMAS):
        op.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
