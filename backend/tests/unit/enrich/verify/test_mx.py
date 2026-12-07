"""``DnsDomainVerifier`` with a fake resolver; no network (04-enrich.md section 9)."""

import asyncio
import smtplib
import socket
from collections.abc import Callable, Sequence

import dns.exception
import dns.rdata
import dns.resolver
import pytest
from dns.rdata import Rdata

from leadatlas.domain import CheckOutcome, EmailHost
from leadatlas.domain.settings import HostPort
from leadatlas.domain.settings.enrich import EnrichSettings
from leadatlas.enrich.verify import (
    DnsAddressResolver,
    DnsDomainVerifier,
    DnspythonResolver,
    email_host,
)
from leadatlas.enrich.verify.mx import MAX_CACHE_ENTRIES
from tests.fakes.clock import FakeClock

Answer = Sequence[Rdata] | BaseException


def err(kind: type[BaseException], **kwargs: object) -> BaseException:
    """Build a dnspython exception (their constructors are untyped)."""
    return kind(**kwargs)


def mx(*records: str) -> tuple[Rdata, ...]:
    return tuple(dns.rdata.from_text("IN", "MX", record) for record in records)


def a(address: str = "93.184.216.34") -> tuple[Rdata, ...]:
    return (dns.rdata.from_text("IN", "A", address),)


class FakeResolver:
    """Scripted answers per (name, rdtype); missing entries raise ``NoAnswer``."""

    def __init__(self, answers: dict[tuple[str, str], Answer] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []
        self.gate: asyncio.Event | None = None

    async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
        self.calls.append((name, rdtype))
        if self.gate is not None:
            await self.gate.wait()
        answer = self.answers.get((name, rdtype), err(dns.resolver.NoAnswer))
        if isinstance(answer, BaseException):
            raise answer
        return answer


def verifier(
    resolver: FakeResolver, clock: FakeClock | None = None, **settings: object
) -> DnsDomainVerifier:
    return DnsDomainVerifier(EnrichSettings(**settings), clock or FakeClock(), resolver=resolver)  # type: ignore[arg-type]


def ok(reason: str) -> CheckOutcome:
    return CheckOutcome(succeeded=True, valid=True, exists=True, reason=reason)


def no_mail(reason: str) -> CheckOutcome:
    return CheckOutcome(succeeded=True, valid=True, exists=False, reason=reason)


def failed(reason: str) -> CheckOutcome:
    return CheckOutcome(succeeded=False, reason=reason)


D = "rahim.com.bd"
CASES: list[tuple[str, dict[tuple[str, str], Answer], CheckOutcome, EmailHost | None]] = [
    (
        "mx",
        {(D, "MX"): mx("10 aspmx.l.google.com.", "20 alt1.aspmx.l.google.com.")},
        ok("mx: 2 records"),
        EmailHost.GOOGLE_WORKSPACE,
    ),
    ("null_mx", {(D, "MX"): mx("0 .")}, no_mail("mx: null mx"), EmailHost.NONE),
    ("localhost_mx", {(D, "MX"): mx("10 localhost.")}, no_mail("mx: null mx"), EmailHost.NONE),
    ("implicit_a", {(D, "A"): a()}, ok("mx: implicit (address record)"), EmailHost.OTHER),
    (
        "implicit_aaaa",
        {
            (D, "A"): err(dns.resolver.NXDOMAIN),
            (D, "AAAA"): (dns.rdata.from_text("IN", "AAAA", "2606:4700::1"),),
        },
        ok("mx: implicit (address record)"),
        EmailHost.OTHER,
    ),
    ("no_records", {}, no_mail("mx: no mx or address record"), EmailHost.NONE),
    ("nxdomain", {(D, "MX"): err(dns.resolver.NXDOMAIN)}, no_mail("dns: nxdomain"), EmailHost.NONE),
    (
        "timeout",
        {(D, "MX"): err(dns.resolver.LifetimeTimeout, timeout=5.0, errors={})},
        failed("dns: timeout"),
        None,
    ),
    ("plain_timeout", {(D, "MX"): err(dns.exception.Timeout)}, failed("dns: timeout"), None),
    ("servfail", {(D, "MX"): err(dns.resolver.NoNameservers)}, failed("dns: servfail"), None),
    ("other_dns", {(D, "MX"): err(dns.exception.SyntaxError)}, failed("dns: error"), None),
    ("os_error", {(D, "MX"): OSError("unreachable")}, failed("dns: error"), None),
    ("fallback_timeout", {(D, "A"): err(dns.exception.Timeout)}, failed("dns: timeout"), None),
    (
        "fallback_servfail",
        {(D, "AAAA"): err(dns.resolver.NoNameservers)},
        failed("dns: servfail"),
        None,
    ),
]


@pytest.mark.parametrize(
    ("answers", "outcome", "host"), [case[1:] for case in CASES], ids=[case[0] for case in CASES]
)
async def test_mx_outcomes(
    answers: dict[tuple[str, str], Answer], outcome: CheckOutcome, host: EmailHost | None
) -> None:
    assert await verifier(FakeResolver(answers)).check_mail_domain(D) == (outcome, host)


async def test_syntax_and_free_mail_need_no_query() -> None:
    resolver = FakeResolver()
    checker = verifier(resolver)
    for bad in ("", "localhost", "a..b.com", "x.notatld", "-bad.com", "co.uk", "a" * 260 + ".com"):
        outcome, host = await checker.check_mail_domain(bad)
        assert outcome == CheckOutcome(succeeded=True, valid=False, reason="syntax: invalid domain")
        assert host is None
    outcome, host = await checker.check_mail_domain("Gmail.com.")
    assert outcome == ok("known: free-mail provider")
    assert host is EmailHost.OTHER
    assert resolver.calls == []


async def test_idn_domain_is_queried_as_a_labels() -> None:
    resolver = FakeResolver(
        {("xn--bcher-kva.de", "MX"): mx("10 mx.bücher.de.".encode("idna").decode())}
    )
    outcome, _ = await verifier(resolver).check_mail_domain("Bücher.de")
    assert outcome.exists is True
    assert resolver.calls == [("xn--bcher-kva.de", "MX")]


@pytest.mark.parametrize(
    ("exchanges", "host"),
    [
        (["aspmx.l.google.com"], EmailHost.GOOGLE_WORKSPACE),
        (["mx1.googlemail.com"], EmailHost.GOOGLE_WORKSPACE),
        (["x.psmtp.com"], EmailHost.GOOGLE_WORKSPACE),
        (["rahim-com.mail.protection.outlook.com"], EmailHost.MICROSOFT_365),
        (["x.mx.microsoft"], EmailHost.MICROSOFT_365),
        (["x.partner.outlook.cn"], EmailHost.MICROSOFT_365),
        (["mx.zoho.eu"], EmailHost.ZOHO),
        (["mx.zohomail.com"], EmailHost.ZOHO),
        (["mail.rahim.com", "aspmx.l.google.com"], EmailHost.GOOGLE_WORKSPACE),
        (["mail.rahim.com"], EmailHost.OTHER),
        (["google.com.evil.net"], EmailHost.OTHER),
    ],
)
def test_mx_host_patterns(exchanges: list[str], host: EmailHost) -> None:
    assert email_host(exchanges) is host


async def test_mx_preference_order_decides_host() -> None:
    resolver = FakeResolver({(D, "MX"): mx("20 mx.zoho.com.", "5 aspmx.l.google.com.")})
    _, host = await verifier(resolver).check_mail_domain(D)
    assert host is EmailHost.GOOGLE_WORKSPACE


async def test_mx_cache_ttl() -> None:
    clock = FakeClock()
    resolver = FakeResolver(
        {(D, "MX"): err(dns.exception.Timeout), ("ok.com", "MX"): mx("1 mx.ok.com.")}
    )
    checker = verifier(resolver, clock)
    await checker.check_mail_domain(D)
    await checker.check_mail_domain(D)
    await checker.check_mail_domain("ok.com")
    assert len(resolver.calls) == 2
    clock.advance(300)
    await checker.check_mail_domain(D)
    await checker.check_mail_domain("ok.com")
    assert resolver.calls.count((D, "MX")) == 2
    assert resolver.calls.count(("ok.com", "MX")) == 1
    clock.advance(86_400)
    await checker.check_mail_domain("ok.com")
    assert resolver.calls.count(("ok.com", "MX")) == 2


async def test_mx_cache_is_bounded() -> None:
    resolver = FakeResolver()
    checker = verifier(resolver)
    for i in range(MAX_CACHE_ENTRIES + 5):
        await checker.check_mail_domain(f"d{i}.com")
    resolver.calls.clear()
    await checker.check_mail_domain("d0.com")
    await checker.check_mail_domain(f"d{MAX_CACHE_ENTRIES + 4}.com")
    assert [name for name, rdtype in resolver.calls if rdtype == "MX"] == ["d0.com"]


async def test_mx_inflight_dedup() -> None:
    resolver = FakeResolver({(D, "MX"): mx("10 mx.rahim.com.bd.")})
    resolver.gate = asyncio.Event()
    checker = verifier(resolver)
    tasks = [asyncio.create_task(checker.check_mail_domain(D)) for _ in range(5)]
    await asyncio.sleep(0)
    resolver.gate.set()
    results = await asyncio.gather(*tasks)
    assert len(set(results)) == 1
    assert resolver.calls == [(D, "MX")]


async def test_own_timeout_guard_and_aclose() -> None:
    resolver = FakeResolver({(D, "MX"): mx("1 mx.x.com.")})
    resolver.gate = asyncio.Event()
    checker = verifier(resolver, dns_timeout_s=0.01)
    outcome, host = await checker.check_mail_domain(D)
    assert (outcome, host) == (failed("dns: timeout"), None)
    pending = asyncio.create_task(checker.check_mail_domain("other.com"))
    await asyncio.sleep(0)
    await checker.aclose()
    with pytest.raises(asyncio.CancelledError):
        await pending


async def test_no_smtp_ever(monkeypatch: pytest.MonkeyPatch) -> None:
    touched: list[str] = []

    def forbid(name: str) -> Callable[..., object]:
        def _raise(*_: object, **__: object) -> object:
            touched.append(name)
            raise AssertionError(name)

        return _raise

    monkeypatch.setattr(socket, "create_connection", forbid("create_connection"))
    monkeypatch.setattr(socket.socket, "connect", forbid("connect"))
    monkeypatch.setattr(smtplib.SMTP, "connect", forbid("smtp"))
    resolver = FakeResolver({(D, "MX"): mx("10 aspmx.l.google.com.")})
    outcome, _ = await verifier(resolver).check_mail_domain(D)
    assert outcome.exists is True
    assert touched == []


async def test_default_resolver_is_dnspython(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[float] = []

    class StubResolver:
        timeout = 0.0
        lifetime = 0.0

        async def resolve(self, _name: str, _rdtype: str, *, search: bool) -> tuple[Rdata, ...]:
            built.append(self.lifetime)
            assert not search
            return mx("1 mx.x.com.")

    monkeypatch.setattr("dns.asyncresolver.Resolver", StubResolver)
    resolver = DnspythonResolver(lifetime_s=5.0)
    assert len(await resolver.query("x.com", "MX")) == 1
    await resolver.query("y.com", "MX")
    assert built == [5.0, 5.0]
    checker = DnsDomainVerifier(EnrichSettings(), FakeClock())
    outcome, _ = await checker.check_mail_domain("x.com")
    assert outcome.exists is True


# ------------------------------------------- the configured DNS server, item C of round 3


class RecordingResolver:
    """A stand-in for ``dns.asyncresolver.Resolver`` that reports how it was configured."""

    timeout = 0.0
    lifetime = 0.0

    def __init__(self, configure: bool = True) -> None:
        self.configure = configure
        self.nameservers: list[str] = []
        self.port = 53
        self.asked: list[tuple[str, str, list[str], int]] = []

    async def resolve(self, name: str, rdtype: str, *, search: bool) -> tuple[Rdata, ...]:
        assert not search
        self.asked.append((name, rdtype, list(self.nameservers), self.port))
        if rdtype == "MX":
            return mx("1 mx.x.com.")
        if rdtype == "AAAA":
            raise err(dns.resolver.NoAnswer)
        return a()


async def test_configured_dns_server_replaces_the_system_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``dns_server`` every query goes to that server and nothing else: the resolver is
    built without the system configuration and told the one name server and port."""
    made: list[RecordingResolver] = []

    def build(configure: bool = True) -> RecordingResolver:
        made.append(RecordingResolver(configure))
        return made[-1]

    monkeypatch.setattr("dns.asyncresolver.Resolver", build)
    resolver = DnspythonResolver(5.0, server=HostPort("DNS.Internal", 5353))
    assert len(await resolver.query("x.com", "MX")) == 1
    assert [(r.configure, r.nameservers, r.port) for r in made] == [(False, ["DNS.Internal"], 5353)]
    assert made[0].asked == [("x.com", "MX", ["DNS.Internal"], 5353)]

    made.clear()
    checker = DnsDomainVerifier(EnrichSettings(dns_server="dns.internal"), FakeClock())
    outcome, _ = await checker.check_mail_domain("y.com")
    assert outcome.exists is True  # the bare host is enough; its port is 53
    assert [(r.configure, r.nameservers, r.port) for r in made] == [(False, ["dns.internal"], 53)]


async def test_without_a_dns_server_the_system_configuration_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[RecordingResolver] = []

    def build(configure: bool = True) -> RecordingResolver:
        made.append(RecordingResolver(configure))
        return made[-1]

    monkeypatch.setattr("dns.asyncresolver.Resolver", build)
    await DnspythonResolver(5.0).query("x.com", "MX")
    await DnsDomainVerifier(EnrichSettings(), FakeClock()).check_mail_domain("y.com")
    assert [r.configure for r in made] == [True, True]  # the system name servers, as before


class AddressQueries:
    """An ``MxResolver`` that answers A and MX and has no AAAA record."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
        self.asked.append((name, rdtype))
        if rdtype == "AAAA":
            raise err(dns.resolver.NoAnswer)
        if rdtype == "MX":
            return mx("1 mx.x.com.")
        return a()


async def test_address_lookups_through_the_dns_server() -> None:
    """``DnsAddressResolver`` is the ``HostResolver`` the doctor uses: A and AAAA, nothing else."""
    resolver = AddressQueries()
    addresses = await DnsAddressResolver(resolver, timeout_s=2.0).resolve("www.google.com")
    assert addresses == ("93.184.216.34",)  # the A record; the AAAA question had no answer
    assert sorted(rdtype for _, rdtype in resolver.asked) == ["A", "AAAA"]


async def test_address_lookups_report_name_errors_and_failures() -> None:
    class NX(AddressQueries):
        async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
            del name, rdtype  # every question is answered "no such name"
            raise err(dns.resolver.NXDOMAIN)

    class Broken(AddressQueries):
        async def query(self, name: str, rdtype: str) -> Sequence[Rdata]:
            del name, rdtype  # every question fails
            raise err(dns.resolver.NoNameservers)

    assert await DnsAddressResolver(NX(), 2.0).resolve("nope.example") == ()  # no such host
    with pytest.raises(OSError):
        await DnsAddressResolver(Broken(), 2.0).resolve("x.example")
