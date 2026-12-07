"""``leadatlas canary``, ``leadatlas db migrate`` and the Phase 2 ``user`` commands."""

from typing import Annotated, Final

import typer

from leadatlas.cli.exits import ExitCode, UsageProblem
from leadatlas.cli.runtime import run_async
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import CanaryMode, CanaryOutcome, CanaryRun, CityLocation, UserRole
from leadatlas.domain.settings import Settings

KEYWORD_MIN, KEYWORD_MAX = 2, 120
CANARY_EXIT: Final[dict[CanaryOutcome, ExitCode]] = {
    CanaryOutcome.PASS: ExitCode.OK,
    CanaryOutcome.WARN: ExitCode.FAILURE,
    CanaryOutcome.FAIL: ExitCode.FAILURE,
}
"""Pass 0, drift (warn or fail) 1; blocked, error, skipped or not run are inconclusive (2)."""

db_app = typer.Typer(help="Database schema tools.", no_args_is_help=True)
user_app = typer.Typer(help="User accounts (available in Phase 2).", no_args_is_help=True)


async def _canary_settings(state: AppState, keyword: str | None, city: str | None) -> Settings:
    settings = state.settings()
    update: dict[str, object] = {}
    if keyword is not None:
        if not KEYWORD_MIN <= len(keyword.strip()) <= KEYWORD_MAX:
            raise UsageProblem(f"--keyword must be {KEYWORD_MIN}..{KEYWORD_MAX} characters")
        update["canary_keyword"] = keyword.strip()
    if city is not None:
        async with state.factories.runtime(settings) as rt:
            area = await rt.geocoder.resolve(CityLocation(name=city))
        update["canary_center"] = area.center
    return settings.model_copy(update=update) if update else settings


def _canary_report(state: AppState, run: CanaryRun | None) -> int:
    if run is None:
        state.result("canary   not run (disabled, or a run started under 60 s ago)")
        state.result_json({"outcome": None})
        return ExitCode.PARTIAL
    state.result(
        f"canary   {run.outcome.value}   places {run.places}   "
        f"duration {run.duration_ms or 0} ms   format_changed {str(run.format_changed).lower()}"
    )
    for reason in run.reasons:
        state.result(f"  reason {reason}")
    state.result_json(
        {
            "outcome": run.outcome.value,
            "places": run.places,
            "reasons": list(run.reasons),
            "duration_ms": run.duration_ms,
            "format_changed": run.format_changed,
            "block_kind": None if run.block_kind is None else run.block_kind.value,
        }
    )
    return CANARY_EXIT.get(run.outcome, ExitCode.PARTIAL)


async def _canary(state: AppState, keyword: str | None, city: str | None) -> int:
    settings = await _canary_settings(state, keyword, city)
    async with state.factories.runtime(settings) as rt:
        run = await rt.canary.run(CanaryMode.FAST)
    return _canary_report(state, run)


def canary(
    ctx: typer.Context,
    keyword: Annotated[str | None, typer.Option("--keyword", help="Override the keyword.")] = None,
    city: Annotated[str | None, typer.Option("--city", help="Override the centre.")] = None,
) -> int:
    """Run the known-answer search and report field coverage."""
    return run_async(_canary(app_state(ctx), keyword, city))


async def _migrate(state: AppState, check: bool, sql: bool) -> int:
    async with state.factories.schema(state.settings()) as schema:
        head = schema.head_revision()
        if sql:
            typer.echo(schema.upgrade_sql())
            return ExitCode.OK
        current = await schema.current_revision()
        if check:
            at_head = current == head
            state.result(
                f"schema at head ({head})"
                if at_head
                else f"schema at {current}, head is {head}; run `leadatlas db migrate`"
            )
            state.result_json({"current": current, "head": head, "at_head": at_head})
            return ExitCode.OK if at_head else ExitCode.FAILURE
        await schema.upgrade()
    state.result(f"migrated {current} -> {head}")
    state.result_json({"previous": current, "head": head})
    return ExitCode.OK


@db_app.command("migrate")
def migrate(
    ctx: typer.Context,
    check: Annotated[
        bool, typer.Option("--check", help="Only verify; exit 1 if not at head.")
    ] = False,
    sql: Annotated[bool, typer.Option("--sql", help="Print the SQL; apply nothing.")] = False,
) -> int:
    """Apply Alembic migrations to head."""
    if check and sql:
        raise UsageProblem("--check and --sql cannot be combined")
    return run_async(_migrate(app_state(ctx), check, sql))


PHASE2: Final = (
    "not available until Phase 2: user accounts need the User model and UserRepo (08-api.md)"
)


@user_app.command("create")
def user_create(
    email: Annotated[str, typer.Option("--email", help="The user's email.")],
    role: Annotated[UserRole, typer.Option("--role")] = UserRole.MEMBER,
    password_stdin: Annotated[bool, typer.Option("--password-stdin")] = False,
) -> int:
    """Create a user; the way to bootstrap the first admin (Phase 2)."""
    del email, role, password_stdin  # declared so --help is complete; unused until Phase 2
    raise UsageProblem(PHASE2)


@user_app.command("set-password")
def user_set_password(
    email: Annotated[str, typer.Option("--email", help="The user's email.")],
    password_stdin: Annotated[bool, typer.Option("--password-stdin")] = False,
) -> int:
    """Reset a password (Phase 2)."""
    del email, password_stdin  # declared so --help is complete; unused until Phase 2
    raise UsageProblem(PHASE2)
