"""Exit-code mapping, default wiring, interrupts and rendering helpers."""

import asyncio
import os
import signal
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
import structlog
from typer.testing import CliRunner

from leadatlas.cli import wiring
from leadatlas.cli.main import build_app
from leadatlas.cli.progress import ProgressPrinter
from leadatlas.cli.render import clock_text, duration_range, size_text
from leadatlas.cli.runtime import CliRuntime
from leadatlas.cli.stats import percent
from leadatlas.cli.wiring import (
    SignalInterrupts,
    configure_logging,
    default_factories,
    load_settings,
)
from leadatlas.domain import (
    ConfigError,
    LocationNotFound,
    SchemaNotCurrentError,
    Settings,
    StorageError,
)
from tests.fakes.factories import make_job
from tests.unit.cli.conftest import SENTINEL
from tests.unit.cli.fakes import FakeRuntime

ARGS = ["jobs", "list"]


def _failing_runtime(fake: FakeRuntime, exc: BaseException) -> CliRunner:
    factories = fake.factories()

    class Broken:
        async def __aenter__(self) -> CliRuntime:
            raise exc

        async def __aexit__(self, *_: object) -> None:
            return None

    def broken(_: Settings) -> Broken:
        return Broken()

    patched = replace(factories, runtime=broken)
    fake.factories = lambda: patched  # type: ignore[method-assign]
    return CliRunner()


@pytest.mark.parametrize(
    ("exc", "code", "message"),
    [
        (ConfigError("database schema is at 0000"), 78, "Configuration error"),
        (StorageError("connection refused"), 69, "Service unavailable (StorageError)"),
        # The domain's class, the one the composition root raises (D1): exit 69, the migrate hint.
        (SchemaNotCurrentError("database schema is at None"), 69, "leadatlas db migrate"),
        (LocationNotFound("no area for 'Atlantis'"), 65, "Error: no area"),
        (KeyboardInterrupt(), 130, ""),
        (RuntimeError(f"{SENTINEL} leaked"), 1, "Unexpected error: RuntimeError"),
    ],
)
def test_exception_mapping(fake: FakeRuntime, exc: BaseException, code: int, message: str) -> None:
    runner = _failing_runtime(fake, exc)
    result = runner.invoke(fake.app(), ARGS)
    assert result.exit_code == code
    assert message in result.stderr
    assert SENTINEL not in result.stderr


def test_verbose_prints_the_traceback(fake: FakeRuntime) -> None:
    runner = _failing_runtime(fake, RuntimeError("detail"))
    result = runner.invoke(fake.app(), ["-v", *ARGS])
    assert result.exit_code == 1
    assert "Traceback" in result.stderr


def _unwire_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the composition root's entry points, as before it provided them."""
    import leadatlas.bootstrap  # noqa: PLC0415 - the module the default factories import

    for name in (
        "open_cli_runtime",
        "open_schema_tools",
        "open_diagnostics",
        "configure_cli_logging",
    ):
        monkeypatch.delattr(leadatlas.bootstrap, name)


def test_bootstrap_not_wired_is_a_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unwire_bootstrap(monkeypatch)
    factories = default_factories()
    settings = Settings(export_dir=tmp_path)
    for open_ in (factories.runtime, factories.schema, factories.diagnostics):
        with pytest.raises(ConfigError, match="composition root"):
            open_(settings)
    with pytest.raises(ConfigError, match="composition root does not provide"):
        configure_logging(0)


def test_default_app_reports_missing_bootstrap(monkeypatch: pytest.MonkeyPatch) -> None:
    from leadatlas.cli.main import app  # noqa: PLC0415 - the production app object

    _unwire_bootstrap(monkeypatch)
    monkeypatch.setattr(structlog, "configure", lambda **_: None)
    result = CliRunner().invoke(app, ["jobs", "list"])
    assert result.exit_code == 78
    assert "composition root" in result.stderr


def test_load_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(load_settings(), Settings)
    monkeypatch.setenv("LEADATLAS_EXPORT_BATCH_ROWS", "-3")
    with pytest.raises(ConfigError, match="export_batch_rows"):
        load_settings()


def test_configure_logging_comes_from_the_composition_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI configures no logging of its own: it hands the verbosity to ``bootstrap``."""
    calls: list[tuple[str, int]] = []

    def composition_root(name: str) -> Callable[[int], None]:
        return lambda verbosity: calls.append((name, verbosity))

    monkeypatch.setattr(wiring, "_bootstrap", composition_root)
    for verbosity in (0, 1, 2, 5):
        configure_logging(verbosity)
    assert calls == [("configure_cli_logging", v) for v in (0, 1, 2, 5)]


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
def test_signal_interrupts() -> None:
    interrupts = SignalInterrupts()

    async def main() -> None:
        with interrupts.install():
            seen = [interrupts.requested]
            os.kill(os.getpid(), signal.SIGINT)
            await asyncio.sleep(0.05)
            seen.append(interrupts.requested)
            assert seen == [False, True]
            os.kill(os.getpid(), signal.SIGINT)
            await asyncio.sleep(0.05)

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(main())


def test_tty_progress_redraws(capsys: pytest.CaptureFixture[str]) -> None:
    job = make_job()
    printer = ProgressPrinter(enabled=True, redraw=True)
    printer.update(job, job.created_at)
    printer.update(job, job.created_at)
    printer.close()
    err = capsys.readouterr().err
    assert err.count("\r[queued] cells 0/0 (0 blocked)") == 2
    assert err.endswith("\n")
    quiet = ProgressPrinter(enabled=False, redraw=False)
    quiet.update(job, job.created_at)
    quiet.close()
    assert capsys.readouterr().err == ""


def test_render_helpers() -> None:
    assert clock_text(3602) == "01:00:02"
    assert clock_text(192) == "03:12"
    assert size_text(512) == "512 B"
    assert size_text(421_888) == "412 KiB"
    assert size_text(5 * 1024 * 1024) == "5.0 MiB"
    assert duration_range(30, 90) == "30\N{EN DASH}90 s"
    assert percent(1, 3) == 33
    assert percent(1, 2) == 50
    assert percent(5, 8) == 63
    assert percent(0, 0) is None


def test_build_app_is_independent_per_factories(fake: FakeRuntime) -> None:
    first, second = build_app(fake.factories()), build_app(fake.factories())
    assert first is not second
