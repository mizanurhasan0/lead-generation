"""Exit codes (07 §12.1) and the single place that maps exceptions to them."""

import traceback
from collections.abc import Callable
from enum import IntEnum
from typing import Final

import typer

from leadatlas.cli.runtime import SchemaNotCurrentError
from leadatlas.domain import (
    ConfigError,
    JobStatus,
    LocationNotFound,
    NotFound,
    OpenDataUnavailable,
    QueueError,
    StorageError,
)


class ExitCode(IntEnum):
    """Process exit codes of every command."""

    OK = 0
    FAILURE = 1
    PARTIAL = 2
    USAGE = 64
    DATA = 65
    UNAVAILABLE = 69
    CONFIG = 78
    CANCELLED = 130


STATUS_EXIT: Final[dict[JobStatus, ExitCode]] = {
    JobStatus.COMPLETED: ExitCode.OK,
    JobStatus.PARTIAL: ExitCode.PARTIAL,
    JobStatus.FAILED: ExitCode.FAILURE,
    JobStatus.CANCELLED: ExitCode.CANCELLED,
}
"""Exit code of a run that ended in a terminal status (07 §15 step 10)."""


class InputDataError(Exception):
    """Input that is well formed but names nothing usable (exit 65), e.g. an unknown job id."""


CLICK_USAGE_EXIT: Final = 2
"""Typer's vendored Click marks every usage error class with ``exit_code = 2``."""


class UsageProblem(typer.BadParameter):
    """A usage error found after option parsing (exit 64)."""

    def format_message(self) -> str:
        """The message alone, without Click's "Invalid value" prefix."""
        return self.message


def is_usage_error(exc: BaseException) -> bool:
    """Whether ``exc`` is a Click usage error (bad option, missing argument, ...)."""
    return isinstance(exc, typer.TyperException) and exc.exit_code == CLICK_USAGE_EXIT


def _message(prefix: str) -> Callable[[BaseException], str]:
    return lambda exc: f"{prefix}{exc}"


_TABLE: Final[
    tuple[tuple[tuple[type[BaseException], ...], ExitCode, Callable[[BaseException], str]], ...]
] = (
    ((typer.Abort, KeyboardInterrupt), ExitCode.CANCELLED, lambda _: "Aborted."),
    ((ConfigError,), ExitCode.CONFIG, _message("Configuration error: ")),
    ((LocationNotFound, NotFound, InputDataError), ExitCode.DATA, _message("Error: ")),
    ((OpenDataUnavailable,), ExitCode.UNAVAILABLE, _message("Open data unavailable: ")),
    (
        (SchemaNotCurrentError,),
        ExitCode.UNAVAILABLE,
        lambda _: "Database schema is not current; run `leadatlas db migrate`",
    ),
    (
        (StorageError, QueueError),
        ExitCode.UNAVAILABLE,
        lambda exc: f"Service unavailable ({type(exc).__name__}); is the database running?",
    ),
)


def _show(exc: BaseException, echo: Callable[[str], None]) -> None:
    show = getattr(exc, "show", None)
    if callable(show):
        show()
    else:  # pragma: no cover - every Typer exception class has show()
        echo(f"Error: {exc}")


def map_exception(exc: BaseException, echo: Callable[[str], None], *, verbose: bool) -> int:
    """Report ``exc`` on stderr through ``echo`` and return its exit code.

    Messages of unexpected exceptions are not printed (they may carry remote text); only the
    exception type, plus the traceback with ``-v``.
    """
    if is_usage_error(exc):
        _show(exc, echo)
        return ExitCode.USAGE
    for types, code, message in _TABLE:
        if isinstance(exc, types):
            echo(message(exc))
            return code
    if isinstance(exc, typer.TyperException):
        _show(exc, echo)
        return exc.exit_code
    echo(f"Unexpected error: {type(exc).__name__} (run with -v for details)")
    if verbose:
        echo("".join(traceback.format_exception(exc)))
    return ExitCode.FAILURE
