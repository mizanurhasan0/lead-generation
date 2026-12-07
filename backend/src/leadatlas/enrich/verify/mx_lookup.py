"""One mail-domain DNS lookup mapped to a ``MailCheck`` (04-enrich.md section 9).

DNS only: no SMTP connection of any kind is ever opened, and MX exchanges are never resolved.
"""

import asyncio
import re
from collections.abc import Sequence
from typing import Protocol

import dns.asyncresolver
import dns.exception
import dns.resolver
from dns.rdata import Rdata
from dns.rdtypes.mxbase import MXBase

from leadatlas.domain import CheckOutcome, EmailHost, MailCheck
from leadatlas.domain.settings import DNS_PORT, HostPort, parse_host_port
from leadatlas.domain.settings.enrich import EnrichSettings
from leadatlas.enrich.extract.email_filters import to_alabels
from leadatlas.enrich.extract.suffix import split_host

RESOLVER_TRY_TIMEOUT_S = 3.0
"""Per-server timeout of the default resolver; ``dns_timeout_s`` is the total lifetime."""
MAX_DOMAIN = 253
MIN_LABELS = 2
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_UNUSABLE_EXCHANGES = frozenset({"", "localhost"})

HOST_PATTERNS: tuple[tuple[EmailHost, tuple[str, ...]], ...] = (
    (EmailHost.GOOGLE_WORKSPACE, (".google.com", ".googlemail.com", ".psmtp.com")),
    (
        EmailHost.MICROSOFT_365,
        (
            ".mail.protection.outlook.com",
            ".outlook.com",
            ".mx.microsoft",
            ".mail.eo.outlook.com",
            ".partner.outlook.cn",
        ),
    ),
    (
        EmailHost.ZOHO,
        (".zoho.com", ".zoho.eu", ".zoho.in", ".zoho.com.au", ".zoho.jp", ".zohomail.com"),
    ),
)


class MxResolver(Protocol):
    """DNS queries for the verifier; raises dnspython exceptions on DNS conditions."""

    async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
        """Return the records of type ``rdtype`` (``MX``, ``A``, ``AAAA``) for ``name``."""


class DnspythonResolver:
    """The default ``MxResolver``: ``dns.asyncresolver`` over the system name servers, or over
    ``server`` alone (the ``dns_server`` setting) when one is configured."""

    def __init__(self, lifetime_s: float, *, server: HostPort | None = None) -> None:
        self._lifetime_s = lifetime_s
        self._server = server
        self._resolver: dns.asyncresolver.Resolver | None = None

    def _build(self) -> dns.asyncresolver.Resolver:
        if self._server is None:
            resolver = dns.asyncresolver.Resolver()  # reads the system resolver configuration
        else:
            resolver = dns.asyncresolver.Resolver(configure=False)  # never the system's
            resolver.nameservers = [self._server.host]
            resolver.port = self._server.port
        resolver.timeout = RESOLVER_TRY_TIMEOUT_S
        resolver.lifetime = self._lifetime_s
        return resolver

    async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
        """Resolve ``name`` without the search list; raises dnspython exceptions."""
        if self._resolver is None:
            self._resolver = await asyncio.to_thread(self._build)
        answer = await self._resolver.resolve(name, rdtype, search=False)
        return tuple(answer)


def normalise_mail_domain(domain: str) -> str | None:
    """Lower-case, strip a trailing dot, convert to A-labels; ``None`` unless a valid DNS name
    with a public suffix and a registrable part."""
    name = to_alabels(domain.strip().lower().removesuffix("."))
    if not name or len(name) > MAX_DOMAIN:
        return None
    labels = name.split(".")
    if len(labels) < MIN_LABELS or not all(_LABEL.fullmatch(label) for label in labels):
        return None
    registrable, suffix = split_host(name)
    return name if registrable and suffix else None


def email_host(exchanges: Sequence[str]) -> EmailHost:
    """Classify the mail host from exchanges in preference order; first vendor match wins."""
    for exchange in exchanges:
        for host, suffixes in HOST_PATTERNS:
            if exchange.endswith(suffixes):
                return host
    return EmailHost.OTHER


def _failure(reason: str) -> MailCheck:
    return CheckOutcome(succeeded=False, reason=reason), None


def _no_mail(reason: str) -> MailCheck:
    return CheckOutcome(succeeded=True, valid=True, exists=False, reason=reason), EmailHost.NONE


def _failure_for(error: BaseException) -> MailCheck:
    if isinstance(error, dns.exception.Timeout | TimeoutError):
        return _failure("dns: timeout")
    if isinstance(error, dns.resolver.NoNameservers):
        return _failure("dns: servfail")
    return _failure("dns: error")


def _mx_result(records: Sequence[Rdata]) -> MailCheck:
    mx = sorted((r for r in records if isinstance(r, MXBase)), key=lambda r: r.preference)
    exchanges = [r.exchange.to_text().lower().rstrip(".") for r in mx]
    usable = [exchange for exchange in exchanges if exchange not in _UNUSABLE_EXCHANGES]
    if not usable:
        return _no_mail("mx: null mx")
    outcome = CheckOutcome(
        succeeded=True, valid=True, exists=True, reason=f"mx: {len(records)} records"
    )
    return outcome, email_host(usable)


async def _has_address(resolver: MxResolver, name: str) -> bool:
    """True when ``name`` has an A or AAAA record; DNS failures propagate."""
    for rdtype in ("A", "AAAA"):
        try:
            if await resolver.query(name, rdtype):
                return True
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
            continue
    return False


async def lookup_mail_domain(resolver: MxResolver, name: str) -> MailCheck:
    """Query ``MX`` for a normalised ``name`` and map the DNS result (section 9 table)."""
    try:
        try:
            records = await resolver.query(name, "MX")
        except dns.resolver.NoAnswer:
            records = ()
        if records:
            return _mx_result(records)
        if await _has_address(resolver, name):
            outcome = CheckOutcome(
                succeeded=True, valid=True, exists=True, reason="mx: implicit (address record)"
            )
            return outcome, EmailHost.OTHER
        return _no_mail("mx: no mx or address record")
    except dns.resolver.NXDOMAIN:
        return _no_mail("dns: nxdomain")
    except (dns.exception.DNSException, OSError, TimeoutError) as error:
        return _failure_for(error)


def configured_dns_server(settings: EnrichSettings) -> HostPort | None:
    """The ``dns_server`` setting as an address; ``None`` leaves the system resolvers in charge.

    Shared by every place that resolves, so they all follow the one setting.
    """
    if settings.dns_server is None:
        return None
    return parse_host_port(settings.dns_server, default_port=DNS_PORT)


class DnsAddressResolver:
    """``HostResolver`` (the fetch layer's) over an ``MxResolver``: A and AAAA questions only.

    The ``doctor`` address lookups go through it when ``dns_server`` is configured, since the
    operating system's own resolver cannot be pointed at one server.
    """

    def __init__(self, resolver: MxResolver, timeout_s: float) -> None:
        self._resolver = resolver
        self._timeout_s = timeout_s

    async def resolve(self, host: str) -> tuple[str, ...]:
        """The addresses of ``host``; ``()`` when it has none.

        Raises ``TimeoutError`` on timeout and ``OSError`` on any other resolver failure, as
        ``HostResolver`` promises.
        """
        try:
            async with asyncio.timeout(self._timeout_s):
                answers = await asyncio.gather(
                    self._addresses(host, "A"), self._addresses(host, "AAAA")
                )
        except TimeoutError:
            raise
        except dns.exception.DNSException as exc:
            raise OSError("dns: failed") from exc
        return tuple(dict.fromkeys(address for answer in answers for address in answer))

    async def _addresses(self, host: str, rdtype: str) -> tuple[str, ...]:
        try:
            records = await self._resolver.query(host, rdtype)
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
            return ()
        found = []
        for record in records:
            address = getattr(record, "address", None)
            if isinstance(address, str):
                found.append(address)
        return tuple(found)
