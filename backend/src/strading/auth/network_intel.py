"""Provider-agnostic network intelligence for suspicious-session signals (B5; owner decision
D-076 item 6).

Impossible-travel and ASN-change signals need an external IP-location/ASN data source. The
owner deferred that source to P12, so this module defines only the interface and the
comparison. The default ``UnavailableNetworkIntelligence`` knows nothing: with it, those
signals are **unavailable, never fabricated**. A P12 adapter implements ``lookup``; its
credentials come from Secret Manager, never from code or docs.

The network-change signal itself needs no provider: it compares the coarse networks
(IPv4 /24, IPv6 /48) the backend already records (``auth.service.coarse_ip``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal, Protocol

# A generous ground speed: faster movement between two sightings is "impossible travel".
MAX_PLAUSIBLE_KMH: Final = 1000.0
EARTH_RADIUS_KM: Final = 6371.0


@dataclass(frozen=True, slots=True)
class NetworkFacts:
    """What a provider knows about one IP address. Any field may be unknown."""

    asn: int | None = None
    latitude: float | None = None
    longitude: float | None = None


class NetworkIntelligence(Protocol):
    async def lookup(self, ip: str) -> NetworkFacts | None: ...


class UnavailableNetworkIntelligence:
    """No external source (until P12): every lookup is unknown."""

    async def lookup(self, ip: str) -> NetworkFacts | None:
        del ip
        return None


SessionSignal = Literal["IMPOSSIBLE_TRAVEL", "ASN_CHANGED"]


def _distance_km(a: NetworkFacts, b: NetworkFacts) -> float | None:
    if None in (a.latitude, a.longitude, b.latitude, b.longitude):
        return None
    lat1, lon1, lat2, lon2 = (
        math.radians(v)  # type: ignore[arg-type]
        for v in (a.latitude, a.longitude, b.latitude, b.longitude)
    )
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def compare(
    previous: NetworkFacts | None,
    previous_at: datetime,
    current: NetworkFacts | None,
    current_at: datetime,
) -> list[SessionSignal]:
    """The signals two sightings support. Unknown facts produce nothing."""
    if previous is None or current is None:
        return []
    found: list[SessionSignal] = []
    if previous.asn is not None and current.asn is not None and previous.asn != current.asn:
        found.append("ASN_CHANGED")
    distance = _distance_km(previous, current)
    hours = max((current_at - previous_at).total_seconds() / 3600, 1 / 60)
    if distance is not None and distance / hours > MAX_PLAUSIBLE_KMH:
        found.append("IMPOSSIBLE_TRAVEL")
    return found
