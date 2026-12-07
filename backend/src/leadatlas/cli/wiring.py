"""Default ``CliFactories``: the seam between the CLI and ``leadatlas.bootstrap``.

``bootstrap`` is imported lazily by name so the CLI never imports ``storage``, ``maps``,
``enrich`` or ``reliability`` itself (07 §18). The composition root must provide four callables.
Three take ``Settings`` and return an async context manager:

- ``open_cli_runtime`` -> ``CliRuntime`` (``build_container(settings, role="cli")``; raises
  ``StorageError`` when the database is unreachable and the domain's ``SchemaNotCurrentError``
  when the schema is not at head, both exit 69; ``ConfigError`` (exit 78) only for bad settings),
- ``open_schema_tools`` -> ``SchemaTools`` (database connection only, no schema check),
- ``open_diagnostics`` -> ``Diagnostics`` (must not fail when the database is down).

The fourth, ``configure_cli_logging(verbosity)``, configures the CLI's logging, which lives in
``reliability``: JSON lines on stderr, warnings by default.
"""

import asyncio
import importlib
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from typing import Final, cast

from pydantic import ValidationError

from leadatlas.cli.runtime import (
    CliFactories,
    CliRuntime,
    Diagnostics,
    OvertureImportPort,
    SchemaTools,
)
from leadatlas.domain import ConfigError
from leadatlas.domain.settings import Settings

BOOTSTRAP_MODULE: Final = "leadatlas.bootstrap"


def _bootstrap(name: str) -> Callable[[Settings], object]:
    try:
        module = importlib.import_module(BOOTSTRAP_MODULE)
        factory = getattr(module, name)
    except (ImportError, AttributeError) as exc:
        msg = f"the composition root does not provide {BOOTSTRAP_MODULE}.{name} yet"
        raise ConfigError(msg) from exc
    return cast("Callable[[Settings], object]", factory)


def open_runtime(settings: Settings) -> AbstractAsyncContextManager[CliRuntime]:
    """The full CLI runtime from the composition root."""
    return cast("AbstractAsyncContextManager[CliRuntime]", _bootstrap("open_cli_runtime")(settings))


def open_schema(settings: Settings) -> AbstractAsyncContextManager[SchemaTools]:
    """Migration tools from the composition root."""
    return cast(
        "AbstractAsyncContextManager[SchemaTools]", _bootstrap("open_schema_tools")(settings)
    )


def open_diagnostics(settings: Settings) -> AbstractAsyncContextManager[Diagnostics]:
    """``doctor`` probes from the composition root."""
    return cast(
        "AbstractAsyncContextManager[Diagnostics]", _bootstrap("open_diagnostics")(settings)
    )


def open_overture(settings: Settings) -> AbstractAsyncContextManager[OvertureImportPort]:
    """The open-data importer from the composition root."""
    return cast(
        "AbstractAsyncContextManager[OvertureImportPort]",
        _bootstrap("open_overture_import")(settings),
    )


def load_settings() -> Settings:
    """Settings from the environment; invalid values are a ``ConfigError``."""
    try:
        return Settings()
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in err["loc"]) for err in exc.errors())
        msg = f"invalid settings: {fields}"
        raise ConfigError(msg) from exc


class SignalInterrupts:
    """First SIGINT sets ``requested``; the second raises ``KeyboardInterrupt`` (exit 130)."""

    def __init__(self) -> None:
        self._count = 0

    @property
    def requested(self) -> bool:
        """Whether the first Ctrl-C has been received."""
        return self._count > 0

    def _on_sigint(self) -> None:
        self._count += 1
        if self._count > 1:
            raise KeyboardInterrupt

    @contextmanager
    def install(self) -> Iterator[None]:
        """Handle SIGINT on the running loop while open; a no-op where that is unsupported."""
        loop = asyncio.get_running_loop()
        try:
            loop.add_signal_handler(signal.SIGINT, self._on_sigint)
        except (NotImplementedError, RuntimeError, ValueError):
            yield
            return
        try:
            yield
        finally:
            loop.remove_signal_handler(signal.SIGINT)


def configure_logging(verbosity: int) -> None:
    """The CLI's logging, configured by the composition root: ``-v`` info, ``-vv`` debug."""
    cast("Callable[[int], None]", _bootstrap("configure_cli_logging"))(verbosity)


def default_factories() -> CliFactories:
    """The production factories."""
    return CliFactories(
        settings=load_settings,
        runtime=open_runtime,
        schema=open_schema,
        diagnostics=open_diagnostics,
        interrupts=SignalInterrupts,
        stdin_is_interactive=sys.stdin.isatty,
        stderr_is_tty=sys.stderr.isatty,
        configure_logging=configure_logging,
        overture=open_overture,
    )
