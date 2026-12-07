"""Server addresses given as settings: the website gateway and the DNS server (R5/B, R5/C).

Both are a ``host:port`` or ``[ipv6]:port``; the DNS server may also be a bare host (port 53).
Anything else is refused when the settings are built: a scheme, a path, a query, a fragment,
whitespace, ``@`` and so credentials, and a port outside 1 to 65535.
"""

import pytest
from pydantic import ValidationError

from leadatlas.domain import Settings
from leadatlas.domain.settings import HostPort, parse_host_port

DNS_PORT = 53
ADDRESSES = [
    "127.0.0.1:8080",
    "gateway.example:3128",
    "[::1]:53",
    "10.0.0.1:1",
    "[2001:db8::1]:65535",
    "GW.Example:53",
    "[2001:db8::1]",
]
BAD_ADDRESSES = [
    "",
    "127.0.0.1:",
    ":8080",
    "127.0.0.1:0",
    "127.0.0.1:65536",
    "127.0.0.1:abc",
    "127.0.0.1:8080:1",
    "127.0.0.1: +8080",
    "http://127.0.0.1:8080",
    "127.0.0.1:8080/",
    "127.0.0.1:8080/x",
    "127.0.0.1:8080?x",
    "127.0.0.1:8080#x",
    "user:pw@127.0.0.1:8080",
    "127.0.0.1@8080",
    "::1:8080",
    "[::1",
    "[::1]8080",
    "[not-an-address]:53",
    "127.0.0.1 8080",
    "gw example",
    "-gw:53",
    "gw-:53",
]


@pytest.mark.parametrize("value", [*ADDRESSES, "resolver"])
def test_dns_server_accepts_a_host_with_or_without_a_port(value: str) -> None:
    assert Settings(dns_server=value).dns_server == value


@pytest.mark.parametrize("value", BAD_ADDRESSES)
def test_dns_server_rejects_anything_else(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(dns_server=value)
    assert "dns_server" in str(caught.value)


WITH_PORT = [value for value in ADDRESSES if not value.endswith("]")]
"""Every address above except the bracketed IPv6 host that carries no port."""


@pytest.mark.parametrize("value", WITH_PORT)
def test_gateway_accepts_a_host_and_a_port(value: str) -> None:
    assert Settings(site_fetch_gateway=value).site_fetch_gateway == value


@pytest.mark.parametrize("value", ["resolver", "[2001:db8::1]", *BAD_ADDRESSES])
def test_gateway_needs_the_port_and_rejects_anything_else(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(site_fetch_gateway=value)
    assert "site_fetch_gateway" in str(caught.value)


def test_both_default_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert (settings.site_fetch_gateway, settings.dns_server) == (None, None)
    monkeypatch.setenv("LEADATLAS_SITE_FETCH_GATEWAY", "null")
    monkeypatch.setenv("LEADATLAS_DNS_SERVER", "null")
    unset = Settings()
    assert (unset.site_fetch_gateway, unset.dns_server) == (None, None)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("127.0.0.1:8080", ("127.0.0.1", 8080)),
        ("GW.Example:53", ("gw.example", 53)),
        ("[2001:DB8::1]:53", ("2001:db8::1", 53)),
    ],
)
def test_parsed_addresses_are_canonical(value: str, expected: tuple[str, int]) -> None:
    assert parse_host_port(value) == HostPort(*expected)


def test_a_bare_host_takes_the_default_port_and_shows_as_given() -> None:
    assert parse_host_port("resolver", default_port=DNS_PORT) == HostPort("resolver", DNS_PORT)
    assert parse_host_port("[::1]", default_port=DNS_PORT) == HostPort("::1", DNS_PORT)
    assert str(HostPort("::1", 5353)) == "[::1]:5353"
    assert str(HostPort("gw.example", 53)) == "gw.example:53"
    with pytest.raises(ValueError, match="port is required"):
        parse_host_port("resolver")
