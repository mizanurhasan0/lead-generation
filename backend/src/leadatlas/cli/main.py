"""The ``leadatlas`` Typer application and the exit-code mapping (07 §12).

Click's own usage-error code (2) would collide with "partial", so the group runs Click in
non-standalone mode and maps every outcome to the codes of 07 §12.1 in one place.
"""

import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Any

import typer
from typer.core import TyperGroup

from leadatlas.cli.commands.doctor import doctor
from leadatlas.cli.commands.enrich_site import enrich_site
from leadatlas.cli.commands.export import export
from leadatlas.cli.commands.jobs import jobs_app
from leadatlas.cli.commands.ops import canary, db_app, user_app
from leadatlas.cli.commands.overture import overture_app
from leadatlas.cli.commands.search import estimate, search
from leadatlas.cli.exits import ExitCode, map_exception
from leadatlas.cli.runtime import CliFactories
from leadatlas.cli.state import AppState
from leadatlas.cli.wiring import default_factories

PROG = "leadatlas"


def _version() -> str:
    try:
        return version("leadatlas")
    except PackageNotFoundError:  # pragma: no cover - running from a source tree
        return "unknown"


class ExitCodeGroup(TyperGroup):
    """Root group: runs Click non-standalone and converts the outcome into an exit code."""

    factories: CliFactories

    def main(
        self,
        args: Sequence[str] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        windows_expand_args: bool = True,
        **extra: Any,
    ) -> Any:
        """Run the command and exit with its code."""
        del standalone_mode  # always non-standalone; the mapping below replaces it
        state = AppState(self.factories)
        try:
            rv = super().main(
                args,
                prog_name or PROG,
                complete_var,
                standalone_mode=False,
                windows_expand_args=windows_expand_args,
                obj=state,
                **extra,
            )
            code = rv if isinstance(rv, int) else ExitCode.OK
        except (Exception, KeyboardInterrupt) as exc:
            code = map_exception(exc, lambda t: typer.echo(t, err=True), verbose=state.verbose > 0)
        sys.exit(int(code))


def _show_version(value: bool) -> None:
    if value:
        typer.echo(f"{PROG} {_version()}")
        raise typer.Exit


def _root(  # noqa: PLR0913, PLR0917 - Typer maps each global option to one parameter
    ctx: typer.Context,
    json_output: Annotated[
        bool, typer.Option("--json", help="Print one JSON object on stdout instead of text.")
    ] = False,
    verbose: Annotated[
        int, typer.Option("--verbose", "-v", count=True, help="INFO logs (-vv: DEBUG) on stderr.")
    ] = 0,
    quiet: Annotated[bool, typer.Option("--quiet", "-q", help="No progress output.")] = False,
    no_color: Annotated[bool, typer.Option("--no-color", help="Disable colours.")] = False,
    show_version: Annotated[
        bool,
        typer.Option("--version", callback=_show_version, is_eager=True, help="Print the version."),
    ] = False,
) -> None:
    """LeadAtlas: collect business listings, enrich websites, score and export leads."""
    del show_version  # handled by its eager callback
    state = ctx.find_object(AppState)
    if state is None:  # pragma: no cover - ExitCodeGroup.main always installs it
        return
    state.json, state.verbose, state.quiet, state.color = json_output, verbose, quiet, not no_color
    if no_color:
        ctx.color = False
    state.factories.configure_logging(verbose)


def build_app(factories: CliFactories) -> typer.Typer:
    """The application with its collaborators; tests pass fake factories."""
    group = type("LeadAtlasGroup", (ExitCodeGroup,), {"factories": factories})
    app = typer.Typer(
        name=PROG,
        cls=group,
        no_args_is_help=True,
        add_completion=False,
        pretty_exceptions_enable=False,
        context_settings={"help_option_names": ["-h", "--help"]},
    )
    app.callback()(_root)
    app.command("search")(search)
    app.command("estimate")(estimate)
    app.add_typer(jobs_app, name="jobs")
    app.add_typer(overture_app, name="overture")
    app.command("export")(export)
    app.command("enrich-site")(enrich_site)
    app.command("doctor")(doctor)
    app.command("canary")(canary)
    app.add_typer(db_app, name="db")
    app.add_typer(user_app, name="user")
    return app


app = build_app(default_factories())
"""The console entry point ``leadatlas = "leadatlas.cli.main:app"``."""
