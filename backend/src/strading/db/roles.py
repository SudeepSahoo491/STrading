"""PostgreSQL group roles (NOLOGIN). Login identities are granted membership per environment:
IAM database users in the cloud (D-022, P12), local login users in development and tests.

* ``strading_migrator`` owns every schema and object; migrations run as this role.
* ``strading_app`` is the consumer API: INSERT/SELECT only on ledger and audit tables.
* ``strading_admin`` is the admin API (P10): like app, plus writes to runtime configuration.
* ``strading_readonly`` is reporting: SELECT only, never idempotency responses.
* ``strading_media`` is the media-processor worker (P4, D-034): it reads upload work and
  writes processing results only. Created by migration 0006, not 0001, so the SQL of the
  applied migration 0001 never changes.
* ``strading_staff`` is the admin API alone (P10, migration 0014): a member of
  ``strading_admin`` (the staff use cases need its writes) that alone holds the staff identity
  tables (password hashes, authenticator secrets, admin sessions). The order-jobs worker stays
  on ``strading_admin`` and never reads them.
"""

from typing import Final

MIGRATOR: Final = "strading_migrator"
APP: Final = "strading_app"
ADMIN: Final = "strading_admin"
READONLY: Final = "strading_readonly"

MEDIA: Final = "strading_media"
STAFF: Final = "strading_staff"

# The roles migration 0001 creates. Never change: 0001 iterates over this tuple.
ALL_ROLES: Final = (MIGRATOR, APP, ADMIN, READONLY)
# Every group role that exists after the latest migration.
ALL_GROUP_ROLES: Final = (*ALL_ROLES, MEDIA, STAFF)
WRITER_ROLES: Final = (APP, ADMIN)
SCHEMAS: Final = ("core", "ledger", "audit", "ops")
