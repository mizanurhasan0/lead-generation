"""The CLI seam of the composition root (R5.2): what ``cli.wiring`` imports by name.

Everything here runs without a database, a browser or a name server. The database URL points at
loopback port 1, which refuses at once, and every other probe is replaced at its module.
"""

import logging
import os
import socket
import sys
import traceback
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, cast

import dns.asyncresolver
import dns.resolver
import pytest
import structlog
from dns.rdata import Rdata
from playwright.async_api import Error as PlaywrightError
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner

from leadatlas import bootstrap
from leadatlas.bootstrap import cli_logging
from leadatlas.bootstrap import diagnostics as probes
from leadatlas.cli.main import build_app
from leadatlas.cli.runtime import CheckLevel as CliCheckLevel
from leadatlas.cli.runtime import CheckResult as CliCheckResult
from leadatlas.cli.runtime import CliRuntime as CliRuntimeOfTheCli
from leadatlas.cli.wiring import default_factories
from leadatlas.domain import (
    ConfigError,
    LeadAtlasError,
    SchemaNotCurrentError,
    Settings,
    StorageError,
)
from leadatlas.enrich.fetch.netguard import SystemResolver
from leadatlas.storage.db import Database
from leadatlas.storage.migrate import head_revision
from tests.unit.jobs.bootstrap_support import (
    LEAK_SENTINEL,
    TEST_KEY,
    UNREACHABLE_URL,
    refuse,
    settings,
)

REAL_RESOLVE_HOST = probes.resolve_host
REAL_MAIL_RECORDS = probes.mail_records
REAL_SYSTEM_RESOLVER = SystemResolver
"""The doctor's own lookup functions, kept before the scripted-probe fixture replaces them."""

OK, FAIL, WARN = "ok", "fail", "warn"
GOOGLE, NOMINATIM = probes.DNS_HOSTS


@pytest.fixture(autouse=True)
def no_leadatlas_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings come from the test, never from the developer's environment."""
    for name in list(os.environ):
        if name.startswith("LEADATLAS_"):
            monkeypatch.delenv(name)


class Probes:
    """Scripted Chrome and DNS probes; records every call."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.chrome_error: BaseException | None = None
        self.mx_error: BaseException | None = None
        self.addresses: dict[str, tuple[str, ...]] = dict.fromkeys(
            probes.DNS_HOSTS, ("203.0.113.7",)
        )

    async def chrome(self) -> str | None:
        self.calls.append("chrome")
        if self.chrome_error is not None:
            raise self.chrome_error
        return "126.0.6478.114"

    async def resolve(self, resolver: object, host: str) -> tuple[str, ...]:
        del resolver
        self.calls.append(f"a:{host}")
        return self.addresses.get(host, ())

    async def mx(self, resolver: object, name: str) -> Sequence[Rdata]:
        del resolver
        self.calls.append(f"mx:{name}")
        if self.mx_error is not None:
            raise self.mx_error
        return (cast("Rdata", object()),)


@pytest.fixture(autouse=True)
def offline_probes(monkeypatch: pytest.MonkeyPatch) -> Probes:
    """Replace the browser and DNS probes of the diagnostics module (never the real ones)."""
    scripted = Probes()
    monkeypatch.setattr(probes, "launch_headless_chrome", scripted.chrome)
    monkeypatch.setattr(probes, "resolve_host", scripted.resolve)
    monkeypatch.setattr(probes, "mail_records", scripted.mx)
    return scripted


def count_disposed_databases(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count ``Database.dispose`` calls and still run it: the proof that a container was closed."""
    calls: list[int] = []
    real = Database.dispose

    async def dispose(self: Database) -> None:
        calls.append(1)
        await real(self)

    monkeypatch.setattr(Database, "dispose", dispose)
    return calls


def text_of(exc: BaseException) -> str:
    """The exception with its whole cause chain, as ``-v`` would print it."""
    return "".join(traceback.format_exception(exc))


# ------------------------------------------------------------------ schema error (D1)


def test_schema_not_current_error_is_a_domain_error() -> None:
    assert issubclass(SchemaNotCurrentError, LeadAtlasError)
    # Neither a plain configuration error (exit 78) nor "is the database running?" (69).
    assert not issubclass(SchemaNotCurrentError, ConfigError)
    assert not issubclass(SchemaNotCurrentError, StorageError)


# ------------------------------------------------------------------ runtime


def test_runtime_has_the_same_fields_as_the_cli_runtime() -> None:
    """The CLI reaches the runtime by attribute; the composition root may not import ``cli``."""
    cli_fields = [f.name for f in fields(CliRuntimeOfTheCli)]
    assert len(cli_fields) == 11
    assert [f.name for f in fields(bootstrap.CliRuntime)] == cli_fields


async def test_runtime_without_settings_is_a_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed = count_disposed_databases(monkeypatch)
    key = SecretStr(TEST_KEY)
    with pytest.raises(ConfigError, match="LEADATLAS_DATABASE_URL"):
        async with bootstrap.open_cli_runtime(Settings.model_validate({"secret_key": key})):
            pass  # never reached
    with pytest.raises(ConfigError, match="LEADATLAS_SECRET_KEY"):
        async with bootstrap.open_cli_runtime(
            Settings.model_validate({"database_url": SecretStr(UNREACHABLE_URL)})
        ):
            pass  # never reached
    assert disposed == []


async def test_unreachable_database_is_a_storage_error_and_the_container_is_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed = count_disposed_databases(monkeypatch)
    with pytest.raises(StorageError) as caught:
        async with bootstrap.open_cli_runtime(settings()):
            pass  # never reached
    assert disposed == [1]
    assert not isinstance(caught.value, ConfigError)
    assert LEAK_SENTINEL not in text_of(caught.value)


# ------------------------------------------------------------------ schema tools


async def test_schema_tools_without_a_database_url_still_render_offline_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No database configured: the offline operations work and open no connection; the online
    ones say what is missing."""
    monkeypatch.setattr(socket.socket, "connect", refuse)
    disposed = count_disposed_databases(monkeypatch)
    async with bootstrap.open_schema_tools(Settings.model_validate({})) as tools:
        head = tools.head_revision()
        sql = tools.upgrade_sql()
        with pytest.raises(ConfigError, match="LEADATLAS_DATABASE_URL"):
            await tools.current_revision()
        with pytest.raises(ConfigError, match="LEADATLAS_DATABASE_URL"):
            await tools.upgrade()
    assert head is not None
    assert "CREATE TABLE business (" in sql
    assert disposed == []  # no engine was ever built


async def test_head_revision_and_upgrade_sql_need_no_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket.socket, "connect", refuse)
    disposed = count_disposed_databases(monkeypatch)
    async with bootstrap.open_schema_tools(settings()) as tools:
        head = tools.head_revision()
        sql = tools.upgrade_sql()
    assert head is not None
    assert sql.startswith("BEGIN;")
    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm;" in sql

    marker = f"UPDATE alembic_version SET version_num='{head}'"  # noqa: S608 - a later revision
    assert marker in sql
    assert sql.rstrip().endswith("COMMIT;")
    assert LEAK_SENTINEL not in sql
    assert disposed == []  # the offline operations build no engine, even with a database set


async def test_schema_tools_report_an_unreachable_database(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed = count_disposed_databases(monkeypatch)
    async with bootstrap.open_schema_tools(settings()) as tools:
        with pytest.raises(StorageError) as caught:
            await tools.current_revision()
        with pytest.raises(StorageError):
            await tools.upgrade()
    assert disposed == [1]  # the online operations built one engine, and it was released
    assert LEAK_SENTINEL not in text_of(caught.value)


# ------------------------------------------------------------------ diagnostics


async def levels(diag: probes.DoctorDiagnostics) -> list[tuple[str, str, str]]:
    """``(name, level, hint)`` of the four probes, in the order ``doctor`` runs them."""
    results = [
        await diag.database(),
        await diag.migrations(),
        await diag.chrome(),
        await diag.dns(),
    ]
    return [(r.name, r.level.value, r.hint) for r in results]


async def test_diagnostics_work_with_the_database_down(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    offline_probes: Probes,
) -> None:
    disposed = count_disposed_databases(monkeypatch)
    async with bootstrap.open_diagnostics(settings()) as diag:
        seen = await levels(diag)
    out, err = capsys.readouterr()
    assert [(name, level) for name, level, _ in seen] == [
        ("database", FAIL),
        ("migrations", FAIL),
        ("chrome", OK),
        ("dns", OK),
    ]
    assert seen[0][2].startswith("unreachable")
    assert "unreachable" in seen[1][2]
    assert "126.0.6478.114" in seen[2][2]
    assert LEAK_SENTINEL not in repr(seen) + out + err
    assert disposed == [1]
    calls = ["chrome", f"a:{GOOGLE}", f"a:{NOMINATIM}", "mx:gmail.com"]
    assert offline_probes.calls == calls


async def test_diagnostics_report_a_missing_database_url() -> None:
    async with bootstrap.open_diagnostics(Settings.model_validate({})) as diag:
        database = await diag.database()
        migrations = await diag.migrations()
    assert database.level.value == migrations.level.value == FAIL
    assert "LEADATLAS_DATABASE_URL" in database.hint


@pytest.mark.parametrize("at_head", [True, False])
async def test_migrations_compare_the_database_with_the_head(
    monkeypatch: pytest.MonkeyPatch, at_head: bool
) -> None:
    current = head_revision() if at_head else "0000_old"

    async def read(engine: AsyncEngine) -> str | None:
        del engine
        return current

    monkeypatch.setattr(probes, "current_revision", read)
    async with bootstrap.open_diagnostics(settings()) as diag:
        result = await diag.migrations()
    if at_head:
        assert (result.level.value, result.hint) == (OK, f"at head ({current})")
    else:
        assert result.level.value == FAIL
        assert (
            result.hint
            == f"schema at 0000_old, head is {head_revision()}; run `leadatlas db migrate`"
        )


async def test_chrome_that_cannot_start_is_a_failure_not_an_error(offline_probes: Probes) -> None:
    offline_probes.chrome_error = PlaywrightError("Executable doesn't exist")
    async with bootstrap.open_diagnostics(settings()) as diag:
        result = await diag.chrome()
    assert (result.level.value, result.hint) == (FAIL, "cannot start Google Chrome (Error)")


@pytest.mark.parametrize(
    ("unresolved", "mx_error", "level"),
    [
        ((), None, OK),
        ((), TimeoutError(), WARN),
        ((NOMINATIM,), None, FAIL),
        ((GOOGLE, NOMINATIM), TimeoutError(), FAIL),
    ],
)
async def test_dns_levels(
    offline_probes: Probes,
    unresolved: tuple[str, ...],
    mx_error: BaseException | None,
    level: str,
) -> None:
    for host in unresolved:
        offline_probes.addresses[host] = ()
    offline_probes.mx_error = mx_error
    async with bootstrap.open_diagnostics(settings()) as diag:
        result = await diag.dns()
    assert result.level.value == level
    if unresolved:
        assert result.hint == "cannot resolve " + ", ".join(unresolved)
    elif mx_error is not None:
        assert result.hint == "address lookups work; the MX lookup failed"


# ------------------------------------------------------------------ the DNS server (item C)


def dns_error(kind: type[BaseException]) -> BaseException:
    """A dnspython exception; their constructors take no typed arguments."""
    return kind()


class DnsServerStub:
    """A stand-in for ``dns.asyncresolver.Resolver`` that reports how it was configured."""

    timeout = 0.0
    lifetime = 0.0

    def __init__(self, configure: bool = True) -> None:
        self.configure = configure
        self.nameservers: list[str] = []
        self.port = 53
        self.asked: list[tuple[str, str]] = []

    async def resolve(self, name: str, rdtype: str, *, search: bool) -> Sequence[Rdata]:
        assert not search
        self.asked.append((name, rdtype))
        if rdtype == "MX":
            return (dns.rdata.from_text("IN", "MX", "10 mx.example-cafe.com."),)
        if rdtype == "A":
            return (dns.rdata.from_text("IN", "A", "203.0.113.7"),)
        raise dns_error(dns.resolver.NoAnswer)


@dataclass
class Stubbed:
    """What a doctored resolver layer built: ``dns.asyncresolver.Resolver``s and system ones."""

    made: list[DnsServerStub] = field(default_factory=list)
    system: list[float] = field(default_factory=list)


def stub_dns(monkeypatch: pytest.MonkeyPatch, stub: type[DnsServerStub] = DnsServerStub) -> Stubbed:
    """Stand in for both resolvers and put the doctor's own lookup functions back in place."""
    seen = Stubbed()

    def build(configure: bool = True) -> DnsServerStub:
        seen.made.append(stub(configure))
        return seen.made[-1]

    def system_resolver(timeout_s: float) -> object:
        seen.system.append(timeout_s)
        return REAL_SYSTEM_RESOLVER(timeout_s)

    monkeypatch.setattr(dns.asyncresolver, "Resolver", build)
    monkeypatch.setattr(probes, "SystemResolver", system_resolver)
    monkeypatch.setattr(probes, "resolve_host", REAL_RESOLVE_HOST)
    monkeypatch.setattr(probes, "mail_records", REAL_MAIL_RECORDS)
    return seen


async def test_doctor_lookups_go_to_the_configured_dns_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``dns_server`` the doctor asks that server for the addresses and the MX record; the
    system resolver configuration is never read."""
    seen = stub_dns(monkeypatch)
    async with bootstrap.open_diagnostics(settings(dns_server="dns.internal:5353")) as diag:
        result = await diag.dns()
    assert result.level.value == OK
    assert [(r.configure, r.nameservers, r.port) for r in seen.made] == [
        (False, ["dns.internal"], 5353),
        (False, ["dns.internal"], 5353),
    ]
    assert seen.system == []
    assert sorted({name for stub in seen.made for name, _ in stub.asked}) == [
        "gmail.com",
        "nominatim.openstreetmap.org",
        "www.google.com",
    ]


async def test_doctor_lookups_read_the_system_resolver_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = stub_dns(monkeypatch)
    cfg = settings()
    async with bootstrap.open_diagnostics(cfg) as diag:
        result = await diag.dns()
    assert result.level.value == OK
    assert [stub.configure for stub in seen.made] == [True]  # system name servers, for the MX
    assert seen.system == [cfg.dns_timeout_s]  # the operating system's own, for the addresses


async def test_a_failing_dns_server_is_never_named_in_the_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Dead(DnsServerStub):
        async def resolve(self, name: str, rdtype: str, *, search: bool) -> Sequence[Rdata]:
            del name, rdtype, search
            raise dns_error(dns.resolver.NoNameservers)

    stub_dns(monkeypatch, Dead)
    async with bootstrap.open_diagnostics(settings(dns_server="dns.internal:5353")) as diag:
        result = await diag.dns()
    assert result.level.value == FAIL
    assert result.hint == f"cannot resolve {GOOGLE}, {NOMINATIM}"


@pytest.mark.parametrize(("number", "level"), [(160_004, OK), (150_004, FAIL), (None, OK)])
async def test_database_version_rule(
    monkeypatch: pytest.MonkeyPatch, number: int | None, level: str
) -> None:
    async def ping(engine: AsyncEngine) -> int | None:
        del engine
        return number

    monkeypatch.setattr(probes, "ping_database", ping)
    async with bootstrap.open_diagnostics(settings()) as diag:
        result = await diag.database()
    assert result.level.value == level
    if number is not None and number // 10_000 < 16:
        assert result.hint == f"PostgreSQL {number // 10_000}; LeadAtlas needs 16 or newer"
    else:
        assert "reachable" in result.hint


async def test_results_have_the_shape_and_levels_the_cli_reads() -> None:
    """The CLI reads ``name``, ``level.value`` and ``hint``; every level is one of its own."""
    async with bootstrap.open_diagnostics(settings()) as diag:
        results = [await diag.database(), await diag.chrome()]
    assert [r.level.value for r in results] == ["fail", "ok"]
    for result in results:
        mirror = CliCheckResult(
            name=result.name, level=CliCheckLevel(result.level.value), hint=result.hint
        )
        assert (mirror.name, mirror.level.value, mirror.hint) == (
            result.name,
            result.level.value,
            result.hint,
        )


# ------------------------------------------------------------------ shared check types (D8)


def test_check_level_and_check_result_live_in_the_domain() -> None:
    """D8: a type the CLI and the composition root share is declared once, in the domain.

    ``cli.runtime`` re-exports them unchanged. ``CheckResult`` is a normal domain model (keyword
    arguments only), and ``CheckLevel`` is one of the domain enums.
    """
    from leadatlas.domain import (  # noqa: PLC0415 - the names under test
        CheckLevel,
        CheckResult,
        enums,
    )

    assert CliCheckLevel is CheckLevel
    assert CliCheckResult is CheckResult
    assert enums.CheckLevel is CheckLevel and CheckLevel in enums.ALL_ENUMS
    assert [(m.name, m.value) for m in CheckLevel] == [
        ("OK", "ok"),
        ("WARN", "warn"),
        ("FAIL", "fail"),
        ("SKIP", "skip"),
    ]
    built = CheckResult(name="python", level=CheckLevel.SKIP, hint="skipped")
    assert (built.name, built.level, built.hint) == ("python", CheckLevel.SKIP, "skipped")
    with pytest.raises(TypeError):  # positional arguments are not a domain model's way
        untyped: Any = CheckResult  # the test deliberately breaks the keyword-only signature
        untyped("python", CheckLevel.SKIP, "skipped")


async def test_diagnostics_return_the_domain_check_result() -> None:
    from leadatlas.domain import CheckLevel, CheckResult  # noqa: PLC0415 - the names under test

    async with bootstrap.open_diagnostics(settings()) as diag:
        database = await diag.database()
        chrome = await diag.chrome()
    assert type(database) is CheckResult
    assert database.level is CheckLevel.FAIL
    assert chrome.level is CheckLevel.OK


# ------------------------------------------------------------------ through the real CLI


@pytest.fixture
def real_cli_logging(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, object]]]:
    """Run the CLI's real logging path (composition root included) without applying it.

    ``structlog.configure`` is recorded instead of run and the root logger is put back, so a
    real-path test changes no logging for the others.
    """
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(structlog, "configure", lambda **kw: calls.append(kw))
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield calls
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


@pytest.fixture
def cli_logging_applied() -> Iterator[None]:
    """Let the CLI configure logging for real during one test, then put everything back."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)
    structlog.reset_defaults()
    structlog.contextvars.clear_contextvars()


def point_at(monkeypatch: pytest.MonkeyPatch, url: str, tmp_path: Path) -> None:
    """Settings for a real CLI run against ``url``; retries are off, so nothing really sleeps."""
    monkeypatch.setenv("LEADATLAS_SECRET_KEY", TEST_KEY)
    monkeypatch.setenv("LEADATLAS_DATABASE_URL", url)
    monkeypatch.setenv("LEADATLAS_DB_RETRY_ATTEMPTS", "0")
    monkeypatch.setenv("LEADATLAS_EXPORT_DIR", str(tmp_path))


@pytest.mark.usefixtures("cli_logging_applied")
def test_doctor_exits_1_when_the_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """End to end, logging included: the real ``doctor`` over the real diagnostics.

    A failing probe must fail the command (D8: the CLI and the composition root share
    ``CheckLevel``). The report, and only the report, is on stdout; the logs are JSON lines on
    stderr (R5.5: the CLI logs through ``reliability.configure_logging``). Chrome and DNS are
    scripted.
    """
    point_at(monkeypatch, UNREACHABLE_URL, tmp_path)
    result = CliRunner().invoke(build_app(default_factories()), ["doctor", "--offline"])
    assert "fail  database" in result.output
    assert result.exit_code == 1
    assert all(line[:4] in {"ok  ", "warn", "fail", "skip"} for line in result.stdout.splitlines())
    assert '"event": "doctor.database_failed"' in result.stderr
    assert '"service": "cli"' in result.stderr
    assert LEAK_SENTINEL not in result.output


def test_cli_exits_69_when_the_database_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, real_cli_logging: list[dict[str, object]]
) -> None:
    """The CLI boundary over the real composition root: unreachable is exit 69, not a traceback."""
    point_at(monkeypatch, UNREACHABLE_URL, tmp_path)
    result = CliRunner().invoke(build_app(default_factories()), ["jobs", "list"])
    assert result.exit_code == 69
    assert "Service unavailable (StorageError); is the database running?" in result.stderr
    assert LEAK_SENTINEL not in result.output
    assert len(real_cli_logging) == 1  # the CLI configured its logging once, through bootstrap


def test_cli_exits_78_without_a_database_url(
    monkeypatch: pytest.MonkeyPatch, real_cli_logging: list[dict[str, object]]
) -> None:
    monkeypatch.setenv("LEADATLAS_SECRET_KEY", TEST_KEY)
    result = CliRunner().invoke(build_app(default_factories()), ["jobs", "list"])
    assert result.exit_code == 78
    assert "Configuration error: LEADATLAS_DATABASE_URL is not set" in result.stderr
    assert len(real_cli_logging) == 1


@pytest.mark.usefixtures("real_cli_logging")
def test_cli_exits_69_for_a_url_the_driver_cannot_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A malformed URL surfaces when the first connection is opened: exit 69, never a traceback."""
    point_at(
        monkeypatch, f"postgresql+asyncpg://u:{LEAK_SENTINEL}@127.0.0.1:1/none?bogus=1", tmp_path
    )
    result = CliRunner().invoke(build_app(default_factories()), ["jobs", "list"])
    assert result.exit_code == 69
    assert "Service unavailable (StorageError)" in result.stderr
    assert LEAK_SENTINEL not in result.output


@pytest.mark.usefixtures("real_cli_logging")
def test_cli_exits_78_for_a_url_no_engine_can_be_built_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A URL SQLAlchemy cannot use is a bad setting: exit 78, and its text is never repeated."""
    point_at(
        monkeypatch, f"postgresql+asyncpg://u:{LEAK_SENTINEL}@127.0.0.1:notaport/none", tmp_path
    )
    result = CliRunner().invoke(build_app(default_factories()), ["jobs", "list"])
    assert result.exit_code == 78
    hint = "Configuration error: LEADATLAS_DATABASE_URL is not a usable database URL"
    assert hint in result.stderr
    assert LEAK_SENTINEL not in result.output


@pytest.mark.usefixtures("real_cli_logging")
def test_db_migrate_sql_prints_the_sql_with_no_database_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``leadatlas db migrate --sql`` is offline: it needs no database, only the dialect."""
    monkeypatch.setenv("LEADATLAS_SECRET_KEY", TEST_KEY)
    result = CliRunner().invoke(build_app(default_factories()), ["db", "migrate", "--sql"])
    assert result.exit_code == 0
    assert result.stdout.startswith("BEGIN;")

    assert "INSERT INTO alembic_version (version_num) VALUES ('0001_initial')" in result.stdout
    assert result.stdout.rstrip().endswith("COMMIT;")


@pytest.mark.usefixtures("real_cli_logging")
def test_db_migrate_without_a_database_is_a_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LEADATLAS_SECRET_KEY", TEST_KEY)
    result = CliRunner().invoke(build_app(default_factories()), ["db", "migrate"])
    assert result.exit_code == 78
    assert "Configuration error: LEADATLAS_DATABASE_URL is not set" in result.stderr


# ------------------------------------------------------------------ the CLI's logging (R5.5)


@pytest.mark.parametrize(
    ("verbosity", "level"),
    [
        (-1, logging.WARNING),
        (0, logging.WARNING),
        (1, logging.INFO),
        (2, logging.DEBUG),
        (5, logging.DEBUG),
    ],
)
def test_cli_logging_is_reliability_logging_on_stderr(
    monkeypatch: pytest.MonkeyPatch, verbosity: int, level: int
) -> None:
    """The CLI may not import ``reliability``: the composition root configures logging for it."""
    calls: list[tuple[str, int | None, object]] = []

    def configure(
        settings: Settings, service: str, *, level: int | None = None, stream: object = None
    ) -> None:
        del settings
        calls.append((service, level, stream))

    monkeypatch.setattr(cli_logging, "configure_logging", configure)
    bootstrap.configure_cli_logging(verbosity)
    assert calls == [("cli", level, sys.stderr)]
