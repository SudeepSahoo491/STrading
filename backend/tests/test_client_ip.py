"""The client address behind Google's proxies (D-127 item 5, F1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from starlette.requests import Request

from strading.core.client_ip import MAX_FORWARDED_ENTRIES, client_ip
from strading.core.config import Settings


def _request(*forwarded: str, peer: str = "169.254.1.1") -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "headers": headers, "client": (peer, 4000)})


def test_local_uses_the_socket_peer_and_ignores_the_header() -> None:
    assert client_ip(_request("203.0.113.9", peer="10.0.0.5"), 0) == "10.0.0.5"


def test_cloud_run_direct_takes_the_entry_google_appended() -> None:
    # The caller sent a forged value; Cloud Run appended the real address at the right.
    assert client_ip(_request("1.2.3.4, 198.51.100.7"), 1) == "198.51.100.7"


def test_load_balancer_takes_the_client_before_the_balancer() -> None:
    forged = "9.9.9.9, 8.8.8.8, 198.51.100.7, 34.120.0.1"
    assert client_ip(_request(forged), 2) == "198.51.100.7"


def test_several_header_lines_are_one_list() -> None:
    assert client_ip(_request("1.1.1.1", "198.51.100.7, 34.120.0.1"), 2) == "198.51.100.7"


def test_ipv6_is_normalised() -> None:
    assert client_ip(_request("2001:DB8::0001, 34.120.0.1"), 2) == "2001:db8::1"


@pytest.mark.parametrize(
    "forwarded",
    [
        (),  # no header: never the proxy's own address
        ("198.51.100.7",),  # shorter than the trusted chain
        ("not-an-ip, 34.120.0.1",),
        ("198.51.100.7:443, 34.120.0.1",),
        (", ".join(["198.51.100.7"] * (MAX_FORWARDED_ENTRIES + 1)),),
    ],
)
def test_unresolvable_addresses_are_none_never_the_proxy(forwarded: tuple[str, ...]) -> None:
    assert client_ip(_request(*forwarded), 2) is None


@pytest.mark.parametrize("env", ["dev", "staging", "prod"])
def test_cloud_environments_must_declare_the_proxy_chain(env: str) -> None:
    db = "postgresql+asyncpg://nobody@127.0.0.1:1/none"
    with pytest.raises(ValidationError, match="TRUSTED_PROXY_HOPS"):
        Settings(env=env, database_url=db)  # type: ignore[arg-type]
    assert Settings(env=env, database_url=db, trusted_proxy_hops=2).trusted_proxy_hops == 2  # type: ignore[arg-type]
