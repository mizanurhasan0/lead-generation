"""The CLI seam of the composition root against PostgreSQL (marker ``db``).

``open_cli_runtime`` and ``open_schema_tools`` are two of the entry points the CLI imports by
name; here they run on a real database, at head and behind it.
"""

import logging
import uuid
from collections.abc import Iterator

import pytest
import structlog
from pydantic import SecretStr
from typer.testing import CliRunner

from leadatlas import bootstrap
from leadatlas.cli.main import build_app
from leadatlas.cli.wiring import default_factories
from leadatlas.domain import JobId, SchemaNotCurrentError, Settings
from leadatlas.storage.db import Database
from tests.integration.db.pg import TEST_SECRET
from tests.integration.pipeline.unmigrated import (
    unmigrated_database,
    unmigrated_database_blocking,
)

pytestmark = pytest.mark.db

FIELDS = (
    "settings",
    "clock",
    "job_service",
    "runner",
    "jobs",
    "businesses",
    "exporter",
    "crawler",
    "health",
    "canary",
    "geocoder",
)
"""What the CLI runtime is read through (07 §16)."""


def configured(url: str) -> Settings:
    return Settings.model_validate({"database_url": SecretStr(url), "secret_key": TEST_SECRET})


def count_disposed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count ``Database.dispose`` calls (the proof that a container was closed) and still run
    it: a replaced ``dispose`` would leak the pooled connections into later tests."""
    calls: list[int] = []
    real = Database.dispose

    async def dispose(self: Database) -> None:
        calls.append(1)
        await real(self)

    monkeypatch.setattr(Database, "dispose", dispose)
    return calls


async def test_runtime_has_every_attribute_and_releases_the_database(
    pg_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    disposed = count_disposed(monkeypatch)
    async with bootstrap.open_cli_runtime(configured(pg_url)) as runtime:
        for name in FIELDS:
            assert getattr(runtime, name) is not None, name
        missing = await runtime.jobs.get(JobId(uuid.uuid4()))  # the repositories work
        assert missing is None
    assert disposed == [1]


async def test_runtime_on_a_schema_behind_head_names_the_migrate_command(
    pg_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    disposed = count_disposed(monkeypatch)
    async with unmigrated_database(pg_url) as url:
        with pytest.raises(SchemaNotCurrentError) as caught:
            async with bootstrap.open_cli_runtime(configured(url)):
                pass  # never reached
    assert str(caught.value).endswith("run `leadatlas db migrate`")
    assert disposed == [1]


async def test_schema_tools_upgrade_an_empty_database_to_head(pg_url: str) -> None:
    async with unmigrated_database(pg_url) as url:
        async with bootstrap.open_schema_tools(configured(url)) as tools:
            head = tools.head_revision()
            assert head is not None
            assert await tools.current_revision() is None  # never migrated
            await tools.upgrade()
            assert await tools.current_revision() == head
        async with bootstrap.open_cli_runtime(configured(url)):
            pass  # the runtime opens once the schema is at head


async def test_diagnostics_report_a_reachable_database_at_head(pg_url: str) -> None:
    async with bootstrap.open_diagnostics(configured(pg_url)) as diagnostics:
        database = await diagnostics.database()
        migrations = await diagnostics.migrations()
    assert (database.level.value, migrations.level.value) == ("ok", "ok")
    assert "PostgreSQL" in database.hint
    assert migrations.hint.startswith("at head (")


@pytest.fixture
def quiet_cli_logging(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Record the CLI's logging configuration instead of applying it to the test process."""
    monkeypatch.setattr(structlog, "configure", lambda **_: None)
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        root.removeHandler(handler)
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)


@pytest.mark.usefixtures("quiet_cli_logging")
def test_cli_exits_69_with_the_migrate_hint_on_a_schema_behind_head(
    pg_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real CLI over the real composition root: behind head is exit 69, never a traceback."""
    with unmigrated_database_blocking(pg_url) as url:
        monkeypatch.setenv("LEADATLAS_SECRET_KEY", TEST_SECRET.get_secret_value())
        monkeypatch.setenv("LEADATLAS_DATABASE_URL", url)
        result = CliRunner().invoke(build_app(default_factories()), ["jobs", "list"])
    assert result.exit_code == 69
    assert "Database schema is not current; run `leadatlas db migrate`" in result.stderr
