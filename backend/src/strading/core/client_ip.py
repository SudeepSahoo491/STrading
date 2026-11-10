"""The caller's IP address behind Google Cloud's proxies (D-127 item 5, finding F1).

Behind Cloud Run and the external Application Load Balancer the socket peer is Google's proxy,
so ``request.client.host`` is the same for every user: a per-IP limit keyed on it would let one
caller exhaust the limit for everyone. The address comes instead from ``X-Forwarded-For``, but
**only from the entries Google's own proxies appended**. Everything to the left of them was sent
by the caller and is never trusted.

``STRADING_TRUSTED_PROXY_HOPS`` is the position of the client's address counted from the right:

* ``0``: no proxy (local and test): the socket peer;
* ``1``: Cloud Run reached directly at its ``run.app`` URL, which appends ``<client>``;
* ``2``: the external Application Load Balancer, which appends ``<client>, <load balancer>``.

A missing, short or malformed header gives ``None``: the per-IP dimension is then skipped (the
other dimensions, per phone, per user and per staff account, still apply) instead of putting
every such caller into one shared bucket. The value is checked through the real proxies in each
environment before acceptance.
"""

from __future__ import annotations

import ipaddress
import logging

from starlette.requests import Request

logger = logging.getLogger(__name__)

FORWARDED_FOR = "x-forwarded-for"
MAX_FORWARDED_ENTRIES = 32


def client_ip(request: Request, trusted_hops: int) -> str | None:
    """The client address as seen by the first trusted proxy, or ``None`` if it is unknown."""
    if trusted_hops == 0:
        return request.client.host if request.client else None
    values = request.headers.getlist(FORWARDED_FOR)
    entries = [part.strip() for value in values for part in value.split(",")]
    if not entries or len(entries) > MAX_FORWARDED_ENTRIES or len(entries) < trusted_hops:
        logger.warning("client_ip_unresolved", extra={"forwarded_entries": len(entries)})
        return None
    candidate = entries[-trusted_hops]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        logger.warning("client_ip_unresolved", extra={"forwarded_entries": len(entries)})
        return None
