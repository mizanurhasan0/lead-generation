"""Public-address rule and host resolution (04-enrich.md section 1.2).

The tables are explicit on purpose: ``ipaddress.is_global`` changed meaning between Python
versions, and a security rule must not move with the interpreter.
"""

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Protocol

from leadatlas.domain import FetchStatus
from leadatlas.domain.settings import HostPort

BLOCKED_V4 = tuple(
    ipaddress.IPv4Network(n)
    for n in (
        "0.0.0.0/8",  # "this network"
        "10.0.0.0/8",  # private
        "172.16.0.0/12",  # private
        "192.168.0.0/16",  # private
        "100.64.0.0/10",  # carrier-grade NAT, includes 100.100.100.200 metadata
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # link-local, includes 169.254.169.254 cloud metadata
        "192.0.0.0/24",  # IETF protocol assignments
        "192.0.2.0/24",  # documentation
        "198.51.100.0/24",  # documentation
        "203.0.113.0/24",  # documentation
        "192.88.99.0/24",  # 6to4 relay anycast
        "198.18.0.0/15",  # benchmarking
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, includes 255.255.255.255
        "168.63.129.16/32",  # Azure platform/metadata address
    )
)
GLOBAL_UNICAST_V6 = ipaddress.IPv6Network("2000::/3")
BLOCKED_V6 = tuple(
    ipaddress.IPv6Network(n)
    for n in (
        "2001::/23",  # IETF protocol assignments: Teredo, benchmarking, ORCHID
        "2001:db8::/32",  # documentation
        "3fff::/20",  # documentation
        "2002::/16",  # 6to4, embeds an IPv4 address
    )
)


def is_public_ip(address: str) -> bool:
    """Return whether ``address`` is a public unicast address per the 1.2 tables.

    Anything unparsable, and any address with a zone id, is not public.
    """
    if "%" in address:
        return False
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return not any(ip in net for net in BLOCKED_V4)
    return ip in GLOBAL_UNICAST_V6 and not any(ip in net for net in BLOCKED_V6)


class HostResolver(Protocol):
    """Resolves a host name to IP strings; shared by the fetcher and the renderer."""

    async def resolve(self, host: str) -> tuple[str, ...]:
        """Return the addresses of ``host``; ``()`` means no such host.

        Raises ``TimeoutError`` on timeout and ``OSError`` on any other resolver failure.
        """


class SystemResolver:
    """``HostResolver`` over the operating system's resolver (``getaddrinfo``)."""

    def __init__(self, timeout_s: float) -> None:
        self._timeout_s = timeout_s

    async def resolve(self, host: str) -> tuple[str, ...]:
        """Resolve ``host`` once, under the configured DNS timeout."""
        loop = asyncio.get_running_loop()
        try:
            async with asyncio.timeout(self._timeout_s):
                infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
                return ()
            raise
        addresses: list[str] = []
        for info in infos:
            addr = str(info[4][0])
            if addr not in addresses:
                addresses.append(addr)
        return tuple(addresses)


@dataclass(frozen=True, slots=True)
class Resolved:
    """Validated addresses of one host, IPv4 first, then IPv6, resolver order within each."""

    addresses: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResolveFailed:
    """Why a host could not be used; ``unsafe`` failures are not breaker failures."""

    status: FetchStatus
    error: str

    @property
    def unsafe(self) -> bool:
        """Return whether the host was rejected for safety rather than unreachable."""
        return self.status is FetchStatus.UNSAFE_TARGET


def order_addresses(addresses: tuple[str, ...]) -> tuple[str, ...]:
    """Return IPv4 addresses first, then IPv6, keeping resolver order within each family."""
    v4 = tuple(a for a in addresses if ":" not in a)
    return v4 + tuple(a for a in addresses if ":" in a)


async def resolve_gateway(resolver: HostResolver, gateway: HostPort) -> Resolved | ResolveFailed:
    """The address a request goes to when ``site_fetch_gateway`` is configured.

    An IP literal is used as it is and a name is resolved, but the public-address rule does not
    run: a gateway may sit anywhere, loopback included, and it is the operator's choice, never
    something a page chose.
    """
    try:
        address = str(ipaddress.ip_address(gateway.host))
    except ValueError:
        address = ""
    if address:
        return Resolved((address,))
    try:
        addresses = await resolver.resolve(gateway.host)
    except TimeoutError:
        return ResolveFailed(FetchStatus.DNS_ERROR, "dns: timeout")
    except OSError:
        return ResolveFailed(FetchStatus.DNS_ERROR, "dns: failed")
    if not addresses:
        return ResolveFailed(FetchStatus.DNS_ERROR, "dns: no such host")
    return Resolved(order_addresses(addresses))


async def resolve_and_validate(
    resolver: HostResolver, host: str, *, is_ip: bool, redirect: bool = False
) -> Resolved | ResolveFailed:
    """Resolve ``host`` once and accept it only if every address is public (1.2)."""
    if is_ip:
        addresses: tuple[str, ...] = (host,)
    else:
        try:
            addresses = await resolver.resolve(host)
        except TimeoutError:
            return ResolveFailed(FetchStatus.DNS_ERROR, "dns: timeout")
        except OSError:
            return ResolveFailed(FetchStatus.DNS_ERROR, "dns: failed")
        if not addresses:
            return ResolveFailed(FetchStatus.DNS_ERROR, "dns: no such host")
    if not all(is_public_ip(a) for a in addresses):
        detail = "redirect to non-public address" if redirect else "non-public address"
        return ResolveFailed(FetchStatus.UNSAFE_TARGET, f"unsafe: {detail}")
    return Resolved(order_addresses(addresses))
