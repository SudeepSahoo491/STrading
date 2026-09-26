"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from strading.db.models.audit import AuditLog
from strading.db.models.identity import (
    AuthChallenge,
    ConsentRecord,
    Device,
    RefreshToken,
    User,
    UserAuthIdentity,
    UserSession,
)
from strading.db.models.ops import IdempotencyKey, OutboxEvent
from strading.db.models.runtime_config import FeatureFlag, PolicyVersion, RemoteConfig

__all__ = [
    "AuditLog",
    "AuthChallenge",
    "ConsentRecord",
    "Device",
    "FeatureFlag",
    "IdempotencyKey",
    "OutboxEvent",
    "PolicyVersion",
    "RefreshToken",
    "RemoteConfig",
    "User",
    "UserAuthIdentity",
    "UserSession",
]
