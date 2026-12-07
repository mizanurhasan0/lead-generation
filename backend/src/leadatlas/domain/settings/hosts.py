"""Server addresses given as settings: a host and a TCP port.

One parsing rule for the website gateway and the DNS server (``EnrichSettings``), shared by the
validators that refuse a bad value and by the code that connects, so the two cannot disagree.
"""

import ipaddress
import re
from dataclasses import dataclass

DNS_PORT = 53
"""The port a ``dns_server`` given as a bare host is reached on."""
MAX_PORT = 65_535
_FORBIDDEN = frozenset(" /?#@")
"""None of these belongs in a server address; ``@`` is what credentials would need."""
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", re.IGNORECASE)
"""A host name or an IPv4 literal; an IPv6 literal goes in brackets."""
_FORM = "must be host:port or [ipv6]:port, without a scheme, a path or credentials"


@dataclass(frozen=True, slots=True)
class HostPort:
    """A server as configured: ``host`` without brackets and in lower case, and a TCP port."""

    host: str
    port: int

    def __str__(self) -> str:
        """``host:port``, the host in brackets when it is an IPv6 literal: all a log may show."""
        shown = f"[{self.host}]" if ":" in self.host else self.host
        return f"{shown}:{self.port}"


def parse_host_port(value: str, *, default_port: int | None = None) -> HostPort:
    """Parse ``host:port`` or ``[ipv6]:port``; a bare ``host`` only with ``default_port``.

    Raises ``ValueError`` for anything else: a scheme, a path, a query, a fragment, whitespace,
    ``@`` and so credentials, a host that is neither a name nor an address, an IPv6 literal
    without brackets, and a port outside 1 to 65535.
    """
    if not value or _FORBIDDEN.intersection(value):
        raise ValueError(_FORM)
    if value.startswith("["):
        return _bracketed(value, default_port)
    host, separator, port_text = value.rpartition(":")
    if not separator:  # a bare host: the whole value is the host
        host = value
    if not _HOST.fullmatch(host):
        msg = "the host must be a name or an IPv4 address; an IPv6 address goes in brackets"
        raise ValueError(msg)
    # A bare host is a host without a port; an empty port after the colon is refused.
    return HostPort(host.lower(), _port(port_text if separator else None, default_port))


def _bracketed(value: str, default_port: int | None) -> HostPort:
    end = value.find("]")
    if end <= 1:  # no closing bracket, or empty ones
        msg = "an IPv6 address goes in brackets, as [address]:port"
        raise ValueError(msg)
    try:
        ipaddress.IPv6Address(value[1:end])
    except ValueError as exc:
        msg = "the brackets must hold an IPv6 address"
        raise ValueError(msg) from exc
    rest = value[end + 1 :]
    if rest and not rest.startswith(":"):
        raise ValueError(_FORM)
    return HostPort(value[1:end].lower(), _port(rest[1:] if rest else None, default_port))


def _port(port_text: str | None, default_port: int | None) -> int:
    if port_text is None:
        if default_port is None:
            msg = "a port is required, as host:port"
            raise ValueError(msg)
        return default_port
    if not port_text.isascii() or not port_text.isdigit() or not 1 <= int(port_text) <= MAX_PORT:
        msg = f"the port must be a number from 1 to {MAX_PORT}"
        raise ValueError(msg)
    return int(port_text)
