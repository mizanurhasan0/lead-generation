"""Per-invocation CLI state: global flags, factories and the two output channels (07 §12).

Results go to stdout, everything else (progress, prompts, notices, logs) to stderr.
"""

import json
from dataclasses import dataclass, field

import typer

from leadatlas.cli.runtime import CliFactories
from leadatlas.domain import JsonValue
from leadatlas.domain.settings import Settings


@dataclass(slots=True)
class AppState:
    """Created once per process invocation and passed to commands as ``ctx.obj``."""

    factories: CliFactories
    json: bool = False
    verbose: int = 0
    quiet: bool = False
    color: bool = True
    _settings: Settings | None = field(default=None, repr=False)

    def settings(self) -> Settings:
        """The settings, loaded on first use (``ConfigError`` when invalid)."""
        if self._settings is None:
            self._settings = self.factories.settings()
        return self._settings

    def result(self, text: str) -> None:
        """A human result line on stdout (suppressed in ``--json`` mode)."""
        if not self.json:
            typer.echo(text)

    def result_json(self, obj: JsonValue) -> None:
        """The one JSON object of a ``--json`` invocation, on stdout."""
        if self.json:
            typer.echo(json.dumps(obj, ensure_ascii=False, sort_keys=False))

    def notice(self, text: str) -> None:
        """A message for the human operator on stderr (suppressed by ``--quiet``)."""
        if not self.quiet:
            typer.echo(text, err=True)

    def warn(self, text: str) -> None:
        """A message on stderr that ``--quiet`` does not suppress."""
        typer.echo(text, err=True)


def app_state(ctx: typer.Context) -> AppState:
    """The ``AppState`` of the running invocation."""
    state = ctx.find_object(AppState)
    if state is None:  # pragma: no cover - main() always installs it
        msg = "AppState missing; invoke through leadatlas.cli.main"
        raise RuntimeError(msg)
    return state
