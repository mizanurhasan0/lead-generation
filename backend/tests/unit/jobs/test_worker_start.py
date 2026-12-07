"""Starting the worker process against a database it cannot use (06 A7.5, 06 B7).

One CRITICAL line names the server and the database but never the URL or the password; the
process then exits non-zero and the container is closed.
"""

import json
import logging
from collections.abc import Iterator

import pytest
import structlog

from leadatlas.domain import SchemaNotCurrentError, Settings
from leadatlas.jobs import process
from leadatlas.storage.db import Database
from tests.unit.jobs.bootstrap_support import LEAK_SENTINEL, UNREACHABLE_URL, settings

EXIT_UNAVAILABLE = 69
"""The worker's exit status when its database cannot be used (the CLI's code for the same)."""


@pytest.fixture
def own_logging() -> Iterator[None]:
    """The worker configures logging for real in these tests; put structlog and logging back."""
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


def count_disposed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count ``Database.dispose`` calls and still run it (the proof that a container closed)."""
    calls: list[int] = []
    real = Database.dispose

    async def dispose(self: Database) -> None:
        calls.append(1)
        await real(self)

    monkeypatch.setattr(Database, "dispose", dispose)
    return calls


def logged(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    text = capsys.readouterr().out
    assert LEAK_SENTINEL not in text
    assert UNREACHABLE_URL not in text
    assert "postgresql" not in text  # no scheme, so no URL ever reached the log
    lines = [json.loads(line) for line in text.splitlines()]
    assert lines, "nothing was logged"
    return lines


@pytest.mark.usefixtures("own_logging")
async def test_unreachable_database_is_one_critical_line_and_a_non_zero_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    disposed = count_disposed(monkeypatch)
    code = await process.serve(settings())
    lines = logged(capsys)
    assert code == process.EXIT_UNAVAILABLE == EXIT_UNAVAILABLE != 0
    assert [line["level"] for line in lines] == ["critical"]  # exactly one line
    (line,) = lines
    assert line["event"] == "worker.start_failed"
    assert line["service"] == "worker"
    assert (line["reason"], line["host"], line["port"], line["database"]) == (
        "StorageError",
        "127.0.0.1",
        1,
        "none",
    )
    assert disposed == [1]


@pytest.mark.usefixtures("own_logging")
async def test_schema_behind_head_names_the_migrate_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def behind_head(engine: object) -> None:
        del engine
        msg = "database schema is at None, expected 0001_initial; run `leadatlas db migrate`"
        raise SchemaNotCurrentError(msg)

    monkeypatch.setattr("leadatlas.jobs.container.check_schema_current", behind_head)
    code = await process.serve(settings())
    (line,) = logged(capsys)
    assert code == EXIT_UNAVAILABLE
    assert (line["level"], line["reason"]) == ("critical", "SchemaNotCurrentError")
    assert line["hint"] == "leadatlas db migrate"


def test_entry_point_exits_with_the_status_serve_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``python -m leadatlas.jobs.worker`` hands ``serve``'s status to the operating system."""
    from leadatlas.jobs import worker  # noqa: PLC0415 - the entry point module

    async def unavailable(settings: Settings) -> int:
        del settings
        return EXIT_UNAVAILABLE

    monkeypatch.setattr(process, "serve", unavailable)
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == EXIT_UNAVAILABLE
