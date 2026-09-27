"""ORM models. Importing this package registers every table on ``Base.metadata``."""

from strading.db.models.audit import AuditLog
from strading.db.models.capacity import (
    CapacityAdjustment,
    CapacityConsumption,
    CapacityLot,
    CapacityReservation,
    CapacityReservationClosure,
)
from strading.db.models.identity import (
    AuthChallenge,
    ConsentRecord,
    Device,
    RefreshToken,
    User,
    UserAuthIdentity,
    UserSession,
)
from strading.db.models.licences import LicenceTransferEvent, License, LicenseStatusEvent
from strading.db.models.listings import Listing, ListingControlResult, ListingStatusEvent
from strading.db.models.ops import EventConsumption, IdempotencyKey, OutboxEvent
from strading.db.models.products import (
    ContentMatchSignal,
    FingerprintBand,
    ModerationCase,
    Product,
    ProductFile,
    ProductFingerprint,
    ProductVersion,
    RightsDeclaration,
    RightsEvidence,
    RightsProvenance,
    Upload,
)
from strading.db.models.runtime_config import FeatureFlag, PolicyVersion, RemoteConfig

__all__ = [
    "AuditLog",
    "AuthChallenge",
    "CapacityAdjustment",
    "CapacityConsumption",
    "CapacityLot",
    "CapacityReservation",
    "CapacityReservationClosure",
    "ConsentRecord",
    "ContentMatchSignal",
    "Device",
    "EventConsumption",
    "FeatureFlag",
    "FingerprintBand",
    "IdempotencyKey",
    "LicenceTransferEvent",
    "License",
    "LicenseStatusEvent",
    "Listing",
    "ListingControlResult",
    "ListingStatusEvent",
    "ModerationCase",
    "OutboxEvent",
    "PolicyVersion",
    "Product",
    "ProductFile",
    "ProductFingerprint",
    "ProductVersion",
    "RefreshToken",
    "RemoteConfig",
    "RightsDeclaration",
    "RightsEvidence",
    "RightsProvenance",
    "Upload",
    "User",
    "UserAuthIdentity",
    "UserSession",
]
