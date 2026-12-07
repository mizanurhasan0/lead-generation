"""``open_diagnostics``: the infrastructure probes of ``leadatlas doctor`` (07 §13.1).

The CLI imports neither ``storage``, ``enrich`` nor ``reliability``, so the probes are built
here. A probe never raises and never echoes what a driver, a server or a resolver says: that
text could carry the database URL. A failure is a ``CheckResult`` with our own short hint, at
most the exception's class name.
"""

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import structlog
from dns.rdata import Rdata
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from leadatlas.domain import CheckLevel, CheckResult, Clock, ConfigError, Settings
from leadatlas.enrich.fetch.netguard import HostResolver, SystemResolver
from leadatlas.enrich.verify import (
    DnsAddressResolver,
    DnspythonResolver,
    MxResolver,
    configured_dns_server,
)
from leadatlas.reliability import SystemClock, SystemRng
from leadatlas.storage import create_database
from leadatlas.storage.migrate import current_revision, head_revision

DNS_HOSTS = ("www.google.com", "nominatim.openstreetmap.org")
"""What the fast transport and the geocoder must be able to resolve (07 §13.1)."""
MX_PROBE_DOMAIN = "gmail.com"
"""A domain that always has MX records: proves the verifier's lookups work."""
PROBE_TIMEOUT_S = 30.0
"""A real bound on a real probe; the clock only measures. Bounds every external call."""
CHROME_LAUNCH_TIMEOUT_MS = 15_000
PAGE_TIMEOUT_MS = 5_000
MIN_POSTGRES_MAJOR = 16
UNCONFIGURED = "LEADATLAS_DATABASE_URL is not set"
MIGRATE_HINT = "run `leadatlas db migrate`"

_log = structlog.get_logger(__name__)


def _result(name: str, level: CheckLevel, hint: str) -> CheckResult:
    """One line of ``doctor``; ``CheckLevel`` and ``CheckResult`` are the domain's (D8)."""
    return CheckResult(name=name, level=level, hint=hint)


async def ping_database(engine: AsyncEngine) -> int | None:
    """``SELECT 1`` and the server's version number (``160004`` for 16.4); ``None`` if unknown."""
    async with asyncio.timeout(PROBE_TIMEOUT_S), engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
        raw = await conn.scalar(text("SHOW server_version_num"))
    return int(raw) if isinstance(raw, str | int) and str(raw).isdigit() else None


async def launch_headless_chrome() -> str | None:
    """Start the installed Chrome headless, open ``about:blank`` and close it; its version."""
    from playwright.async_api import async_playwright  # noqa: PLC0415 - starts the driver process

    async with asyncio.timeout(PROBE_TIMEOUT_S), async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            channel="chrome", headless=True, timeout=CHROME_LAUNCH_TIMEOUT_MS
        )
        try:
            context = await browser.new_context()
            page = await context.new_page()
            await page.goto("about:blank", timeout=PAGE_TIMEOUT_MS)
            return browser.version
        finally:
            await browser.close()


def _host_resolver(settings: Settings) -> HostResolver:
    """The resolver of the doctor's address lookups: the ``dns_server``, else the system's own."""
    server = configured_dns_server(settings)
    if server is None:
        return SystemResolver(settings.dns_timeout_s)
    return DnsAddressResolver(
        DnspythonResolver(settings.dns_timeout_s, server=server), settings.dns_timeout_s
    )


async def resolve_host(resolver: HostResolver, host: str) -> tuple[str, ...]:
    """The addresses of ``host`` through the resolver in use."""
    return await resolver.resolve(host)


async def mail_records(resolver: MxResolver, name: str) -> Sequence[Rdata]:
    """The MX records of ``name`` through the resolver in use."""
    return await resolver.query(name, "MX")


async def _resolves(resolver: HostResolver, host: str) -> bool:
    try:
        return bool(await resolve_host(resolver, host))
    except Exception as exc:  # boundary: a probe reports, it never raises
        _log.warning("doctor.dns_failed", host=host, error=type(exc).__name__)
        return False


async def _has_mail_records(resolver: MxResolver) -> bool:
    try:
        return bool(await mail_records(resolver, MX_PROBE_DOMAIN))
    except Exception as exc:  # boundary: a probe reports, it never raises
        _log.warning("doctor.mx_failed", error=type(exc).__name__)
        return False


class DoctorDiagnostics:
    """The ``Diagnostics`` of ``cli.runtime``, satisfied structurally."""

    def __init__(self, settings: Settings, clock: Clock, engine: AsyncEngine | None) -> None:
        self._settings = settings
        self._clock = clock
        self._engine = engine
        # Both follow ``dns_server``; with it unset they are the system resolvers, as before.
        self._hosts = _host_resolver(settings)
        self._mx: MxResolver = DnspythonResolver(
            settings.dns_timeout_s, server=configured_dns_server(settings)
        )

    async def database(self) -> CheckResult:
        """Connect, ``SELECT 1`` and read the server version (PostgreSQL 16 or newer)."""
        if self._engine is None:
            return _result("database", CheckLevel.FAIL, UNCONFIGURED)
        started = self._clock.now()
        try:
            number = await ping_database(self._engine)
        except Exception as exc:  # boundary: a probe reports, it never raises
            _log.warning("doctor.database_failed", error=type(exc).__name__)
            return _result("database", CheckLevel.FAIL, f"unreachable ({type(exc).__name__})")
        elapsed_ms = int((self._clock.now() - started).total_seconds() * 1000)
        major = None if number is None else number // 10_000
        if major is not None and major < MIN_POSTGRES_MAJOR:
            hint = f"PostgreSQL {major}; LeadAtlas needs {MIN_POSTGRES_MAJOR} or newer"
            return _result("database", CheckLevel.FAIL, hint)
        version = "server version unknown" if major is None else f"PostgreSQL {major}"
        return _result("database", CheckLevel.OK, f"{version} reachable ({elapsed_ms} ms)")

    async def migrations(self) -> CheckResult:
        """Alembic's current revision against the head of the migration scripts."""
        if self._engine is None:
            return _result("migrations", CheckLevel.FAIL, UNCONFIGURED)
        try:
            async with asyncio.timeout(PROBE_TIMEOUT_S):
                current = await current_revision(self._engine)
        except Exception as exc:  # boundary: a probe reports, it never raises
            _log.warning("doctor.migrations_failed", error=type(exc).__name__)
            hint = "cannot read the schema; the database is unreachable"
            return _result("migrations", CheckLevel.FAIL, hint)
        head = head_revision()
        if current == head:
            return _result("migrations", CheckLevel.OK, f"at head ({head})")
        hint = f"schema at {current}, head is {head}; {MIGRATE_HINT}"
        return _result("migrations", CheckLevel.FAIL, hint)

    async def chrome(self) -> CheckResult:
        """Launch the installed Chrome headless, open ``about:blank``, close it."""
        try:
            version = await launch_headless_chrome()
        except Exception as exc:  # boundary: a probe reports, it never raises
            _log.warning("doctor.chrome_failed", error=type(exc).__name__)
            return _result(
                "chrome", CheckLevel.FAIL, f"cannot start Google Chrome ({type(exc).__name__})"
            )
        return _result("chrome", CheckLevel.OK, f"Google Chrome {version or 'started'}")

    async def dns(self) -> CheckResult:
        """Resolve the Google and Nominatim hosts, then look up MX records."""
        resolved = [await _resolves(self._hosts, host) for host in DNS_HOSTS]
        missing = [host for host, ok in zip(DNS_HOSTS, resolved, strict=True) if not ok]
        if missing:
            return _result("dns", CheckLevel.FAIL, "cannot resolve " + ", ".join(missing))
        if not await _has_mail_records(self._mx):
            hint = "address lookups work; the MX lookup failed"
            return _result("dns", CheckLevel.WARN, hint)
        return _result(
            "dns", CheckLevel.OK, f"{len(DNS_HOSTS)} hosts resolved; the MX lookup works"
        )


@asynccontextmanager
async def open_diagnostics(settings: Settings) -> AsyncIterator[DoctorDiagnostics]:
    """The probes for ``settings``; they report a missing or unreachable database, never raise."""
    clock = SystemClock()
    try:
        db = create_database(settings, clock, SystemRng())
    except ConfigError:  # no database_url: the probes say so and the other checks still run
        db = None
    try:
        yield DoctorDiagnostics(settings, clock, None if db is None else db.engine)
    finally:
        if db is not None:
            await db.dispose()
