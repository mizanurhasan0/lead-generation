"""``leadatlas doctor``: environment checks, each ``ok``, ``warn`` or ``fail`` with a hint."""

import sys
import tempfile
from pathlib import Path
from typing import Annotated, Final

import typer

from leadatlas.cli.exits import ExitCode
from leadatlas.cli.runtime import CheckLevel, CheckResult, Diagnostics, run_async
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import ConfigError
from leadatlas.domain.settings import Settings

MIN_PYTHON: Final = (3, 13)
MIN_SECRET_KEY: Final = 32


def check_python(version: tuple[int, int]) -> CheckResult:
    """Python 3.13 or newer."""
    text = f"{version[0]}.{version[1]}"
    if version < MIN_PYTHON:
        hint = f"{text}; LeadAtlas needs Python 3.13+"
        return CheckResult(name="python", level=CheckLevel.FAIL, hint=hint)
    return CheckResult(name="python", level=CheckLevel.OK, hint=text)


def check_settings(state: AppState) -> tuple[CheckResult, Settings | None]:
    """Settings load, and ``secret_key`` is set with at least 32 characters."""
    try:
        settings = state.settings()
    except ConfigError as exc:
        return CheckResult(name="settings", level=CheckLevel.FAIL, hint=str(exc)), None
    key = settings.secret_key
    if key is None or len(key.get_secret_value()) < MIN_SECRET_KEY:
        hint = "set LEADATLAS_SECRET_KEY to at least 32 random characters"
        return CheckResult(name="settings", level=CheckLevel.FAIL, hint=hint), settings
    return CheckResult(name="settings", level=CheckLevel.OK, hint="loaded"), settings


def check_export_dir(directory: Path) -> CheckResult:
    """A temporary file can be created and deleted in ``export_dir``."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".doctor-", delete=True):
            pass
    except OSError as exc:
        hint = f"{directory} is not writable ({type(exc).__name__})"
        return CheckResult(name="export_dir", level=CheckLevel.FAIL, hint=hint)
    return CheckResult(name="export_dir", level=CheckLevel.OK, hint=str(directory))


async def _probes(diag: Diagnostics, offline: bool) -> list[CheckResult]:
    results = [await diag.database(), await diag.migrations(), await diag.chrome()]
    if offline:
        results.append(CheckResult(name="dns", level=CheckLevel.SKIP, hint="skipped (--offline)"))
    else:
        results.append(await diag.dns())
    return results


async def _doctor(state: AppState, offline: bool) -> int:
    results = [check_python((sys.version_info.major, sys.version_info.minor))]
    settings_check, settings = check_settings(state)
    results.append(settings_check)
    if settings is None:
        hint = "skipped (settings did not load)"
        names = ("database", "migrations", "chrome", "export_dir", "dns")
        results.extend(CheckResult(name=n, level=CheckLevel.SKIP, hint=hint) for n in names)
    else:
        async with state.factories.diagnostics(settings) as diag:
            probes = await _probes(diag, offline)
        results.extend(probes[:3])
        results.append(check_export_dir(settings.export_dir))
        results.append(probes[3])
    failed = any(r.level is CheckLevel.FAIL for r in results)
    for r in results:
        state.result(f"{r.level.value:<4}  {r.name:<11} {r.hint}")
    state.result_json(
        {
            "ok": not failed,
            "checks": [{"name": r.name, "level": r.level.value, "hint": r.hint} for r in results],
        }
    )
    return ExitCode.FAILURE if failed else ExitCode.OK


def doctor(
    ctx: typer.Context,
    offline: Annotated[bool, typer.Option("--offline", help="Skip network checks (DNS).")] = False,
) -> int:
    """Check Python, settings, database, migrations, Chrome, export directory and DNS."""
    return run_async(_doctor(app_state(ctx), offline))
