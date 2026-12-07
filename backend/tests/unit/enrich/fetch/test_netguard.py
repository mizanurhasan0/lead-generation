"""Public-address rule (04-enrich.md section 1.2) and host resolution."""

import asyncio
import ipaddress
import socket

import pytest

from leadatlas.domain import FetchStatus
from leadatlas.enrich.fetch.netguard import (
    BLOCKED_V4,
    Resolved,
    ResolveFailed,
    SystemResolver,
    is_public_ip,
    order_addresses,
    resolve_and_validate,
)
from tests.unit.enrich.fetch.helpers import FakeResolver

V4_RANGES = [
    "0.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
    "127.0.0.0/8", "169.254.0.0/16", "192.0.0.0/24", "192.0.2.0/24", "198.51.100.0/24",
    "203.0.113.0/24", "192.88.99.0/24", "198.18.0.0/15", "224.0.0.0/4", "240.0.0.0/4",
    "168.63.129.16/32",
]  # fmt: skip


@pytest.mark.parametrize("cidr", V4_RANGES)
def test_blocked_ipv4_ranges(cidr: str) -> None:
    net = ipaddress.IPv4Network(cidr)
    assert not is_public_ip(str(net.network_address))
    assert not is_public_ip(str(net.broadcast_address))
    before = int(net.network_address) - 1
    after = int(net.broadcast_address) + 1
    for neighbour in (before, after):
        if 0 <= neighbour < 2**32:
            ip = ipaddress.IPv4Address(neighbour)
            inside_other = any(ip in other for other in BLOCKED_V4)
            assert is_public_ip(str(ip)) is not inside_other


def test_blocked_ipv4_table_matches_spec() -> None:
    assert {str(n) for n in BLOCKED_V4} == set(V4_RANGES)
    assert not is_public_ip("169.254.169.254")
    assert not is_public_ip("100.100.100.200")
    assert not is_public_ip("255.255.255.255")
    assert is_public_ip("93.184.216.34")


@pytest.mark.parametrize(
    "address",
    [
        "::1",  # loopback
        "::",  # unspecified
        "::ffff:127.0.0.1",  # IPv4-mapped
        "::ffff:93.184.216.34",  # IPv4-mapped public is still rejected
        "::93.184.216.34",  # IPv4-compatible
        "64:ff9b::7f00:1",  # NAT64
        "64:ff9b:1::1",  # local-use NAT64
        "100::1",  # discard
        "fc00::1",  # unique local
        "fd12:3456::1",  # unique local
        "fe80::1",  # link-local
        "fec0::1",  # site-local
        "ff02::1",  # multicast
        "2001::1",  # Teredo
        "2001:2::1",  # benchmarking
        "2001:10::1",  # ORCHID
        "2001:20::1",  # ORCHIDv2
        "2001:db8::1",  # documentation
        "3fff::1",  # documentation
        "2002:7f00:1::1",  # 6to4
        "fe80::1%eth0",  # zone id
    ],
)
def test_blocked_ipv6_ranges(address: str) -> None:
    assert not is_public_ip(address)


@pytest.mark.parametrize("address", ["2606:4700::1", "2a00:1450:4001::1", "2001:4860::8888"])
def test_public_ipv6_allowed(address: str) -> None:
    assert is_public_ip(address)


def test_garbage_is_not_public() -> None:
    assert not is_public_ip("not-an-ip")


async def test_mixed_public_and_private_answers_rejected() -> None:
    resolver = FakeResolver({"mixed.com": ("93.184.216.34", "10.0.0.1", "2606:4700::1")})
    outcome = await resolve_and_validate(resolver, "mixed.com", is_ip=False)
    assert outcome == ResolveFailed(FetchStatus.UNSAFE_TARGET, "unsafe: non-public address")
    redirected = await resolve_and_validate(resolver, "mixed.com", is_ip=False, redirect=True)
    assert isinstance(redirected, ResolveFailed)
    assert redirected.error == "unsafe: redirect to non-public address"
    assert redirected.unsafe


async def test_resolve_orders_ipv4_first_and_handles_failures() -> None:
    resolver = FakeResolver(
        {"ok.com": ("2606:4700::1", "93.184.216.34", "2606:4700::2", "93.184.216.35")},
        timeouts={"slow.com"},
        failures={"broken.com"},
    )
    ok = await resolve_and_validate(resolver, "ok.com", is_ip=False)
    assert ok == Resolved(("93.184.216.34", "93.184.216.35", "2606:4700::1", "2606:4700::2"))
    assert await resolve_and_validate(resolver, "nohost.com", is_ip=False) == ResolveFailed(
        FetchStatus.DNS_ERROR, "dns: no such host"
    )
    slow = await resolve_and_validate(resolver, "slow.com", is_ip=False)
    assert isinstance(slow, ResolveFailed)
    assert slow.error == "dns: timeout"
    assert not slow.unsafe
    broken = await resolve_and_validate(resolver, "broken.com", is_ip=False)
    assert isinstance(broken, ResolveFailed)
    assert broken.error == "dns: failed"


async def test_ip_literal_skips_resolver() -> None:
    resolver = FakeResolver({})
    assert await resolve_and_validate(resolver, "93.184.216.34", is_ip=True) == Resolved(
        ("93.184.216.34",)
    )
    blocked = await resolve_and_validate(resolver, "127.0.0.1", is_ip=True)
    assert isinstance(blocked, ResolveFailed)
    assert resolver.calls == []


def test_order_addresses() -> None:
    assert order_addresses(("::1", "1.1.1.1")) == ("1.1.1.1", "::1")


async def test_system_resolver_maps_no_name(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()

    async def no_name(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror(socket.EAI_NONAME, "no name")

    monkeypatch.setattr(loop, "getaddrinfo", no_name)
    assert await SystemResolver(1.0).resolve("x.com") == ()


async def test_system_resolver_dedups_and_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = asyncio.get_running_loop()
    infos = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700::1", 0, 0, 0)),
    ]

    async def answer(*_args: object, **_kwargs: object) -> list[object]:
        return list(infos)

    monkeypatch.setattr(loop, "getaddrinfo", answer)
    assert await SystemResolver(1.0).resolve("x.com") == ("93.184.216.34", "2606:4700::1")

    async def fail(*_args: object, **_kwargs: object) -> list[object]:
        raise socket.gaierror(socket.EAI_FAIL, "fail")

    monkeypatch.setattr(loop, "getaddrinfo", fail)
    with pytest.raises(OSError, match="fail"):
        await SystemResolver(1.0).resolve("x.com")
