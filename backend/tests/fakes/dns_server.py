"""A local fake DNS server: mail-domain and address lookups answered from a script.

The product's mail verification and the ``doctor`` probes talk to it through ``dns_server``
(``enrich/verify/mx_lookup.py``). UDP only, on 127.0.0.1: the answers are small, so a client never
falls back to TCP. Built on dnspython's message codec, a dependency of the product; there is no
server library here.

A zone table maps a lower-case name to its ``DnsAnswer``; a name that is not in the table does not
exist (NXDOMAIN). Every question received is kept in ``queries``.
"""

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Literal, Self, cast

import dns.exception
import dns.message
import dns.rcode
import dns.rdatatype
import dns.rrset

Rcode = Literal["NOERROR", "NXDOMAIN", "SERVFAIL"]
TTL = 300
"""Seconds a client may cache an answer; a test never relies on it."""
QUESTION_TYPES = ("MX", "A", "AAAA")


@dataclass(frozen=True, slots=True)
class DnsAnswer:
    """One scripted answer: a reply code and the records of the asked type."""

    rcode: Rcode = "NOERROR"
    mx: tuple[str, ...] = ()
    """``"preference exchange."`` entries, as a zone file writes them."""
    a: tuple[str, ...] = ()

    def records(self, kind: str) -> tuple[str, ...]:
        """The records to answer a question of type ``kind`` (none for any other type)."""
        return {"MX": self.mx, "A": self.a}.get(kind, ())


def mx(*exchanges: str, preference: int = 10) -> DnsAnswer:
    """A domain whose mail is accepted by ``exchanges``, in preference order."""
    return DnsAnswer(mx=tuple(f"{preference} {exchange}" for exchange in exchanges))


NULL_MX = DnsAnswer(mx=("0 .",))
"""RFC 7505: the domain takes no mail at all (``MX_FAIL``)."""
SERVFAIL = DnsAnswer(rcode="SERVFAIL")
"""The server fails: the check did not succeed, so no flag is added."""
IMPLICIT_MX = DnsAnswer(a=("127.0.0.1",))
"""No MX record but an address: mail is accepted implicitly (04 section 9)."""
NOT_FOUND = DnsAnswer(rcode="NXDOMAIN")
PROBE_ZONE: Mapping[str, DnsAnswer] = {
    "gmail.com": mx("gmail-smtp-in.l.google.com."),
    "www.google.com": DnsAnswer(a=("127.0.0.1",)),
    "nominatim.openstreetmap.org": DnsAnswer(a=("127.0.0.1",)),
}
"""What ``leadatlas doctor`` without ``--offline`` asks for."""


@dataclass(slots=True)
class FakeDnsServer:
    """The scripted zones on one UDP port; ``queries`` is the proof of what was asked."""

    zones: Mapping[str, DnsAnswer] = field(default_factory=dict)
    queries: list[tuple[str, str]] = field(default_factory=list)
    malformed: list[bytes] = field(default_factory=list)
    """Datagrams that were not a question a DNS client of the product would send."""
    errors: list[Exception] = field(default_factory=list)
    """Send errors of the socket (a client that went away)."""
    _transport: asyncio.DatagramTransport | None = None
    port: int = 0

    @property
    def address(self) -> str:
        """The value of ``dns_server``."""
        return f"127.0.0.1:{self.port}"

    def asked(self, rdtype: str) -> list[str]:
        """The names asked for with a record type, in order."""
        return [name for name, kind in self.queries if kind == rdtype]

    async def __aenter__(self) -> Self:
        loop = asyncio.get_running_loop()
        self._transport, _ = await loop.create_datagram_endpoint(
            lambda: _Udp(self._reply, self.errors), local_addr=("127.0.0.1", 0)
        )
        self.port = self._transport.get_extra_info("sockname")[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def _reply(self, data: bytes) -> bytes | None:
        """The wire answer to one question, or ``None`` for a datagram that carries none."""
        try:
            query = dns.message.from_wire(data)
        except dns.exception.DNSException:
            self.malformed.append(data)  # without a readable id there is nothing to answer
            return None
        response = dns.message.make_response(query)
        for question in query.question:
            name = question.name.to_text().rstrip(".").lower()
            kind = dns.rdatatype.to_text(question.rdtype)
            self.queries.append((name, kind))
            answer = self.zones.get(name, NOT_FOUND)
            if answer.rcode != "NOERROR":
                response.set_rcode(getattr(dns.rcode, answer.rcode))
                break
            records = answer.records(kind) if kind in QUESTION_TYPES else ()
            if records:
                response.answer.append(
                    dns.rrset.from_text(question.name, TTL, "IN", kind, *records)
                )
        return response.to_wire()


class _Udp(asyncio.DatagramProtocol):
    """Answers each datagram with the bytes its owner builds for it."""

    def __init__(self, reply: Callable[[bytes], bytes | None], errors: list[Exception]) -> None:
        self._reply = reply
        self._errors = errors
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        # A datagram endpoint hands its protocol a DatagramTransport (asyncio's own contract).
        self._transport = cast("asyncio.DatagramTransport", transport)

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        transport = self._transport
        if transport is None:
            return
        wire = self._reply(data)
        if wire is not None:
            transport.sendto(wire, addr)

    def error_received(self, exc: Exception) -> None:
        """A send that failed (its client went away) is kept, not hidden."""
        self._errors.append(exc)
