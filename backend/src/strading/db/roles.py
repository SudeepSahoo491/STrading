"""PostgreSQL group roles (NOLOGIN). Login identities are granted membership per environment:
IAM database users in the cloud (D-022, P12), local login users in development and tests.

* ``strading_migrator`` owns every schema and object; migrations run as this role.
* ``strading_app`` is the consumer API: INSERT/SELECT only on ledger and audit tables.
* ``strading_admin`` is the admin API (P10): like app, plus writes to runtime configuration.
* ``strading_readonly`` is reporting: SELECT only, never idempotency responses.
"""

from typing import Final

MIGRATOR: Final = "strading_migrator"
APP: Final = "strading_app"
ADMIN: Final = "strading_admin"
READONLY: Final = "strading_readonly"

ALL_ROLES: Final = (MIGRATOR, APP, ADMIN, READONLY)
WRITER_ROLES: Final = (APP, ADMIN)
SCHEMAS: Final = ("core", "ledger", "audit", "ops")
