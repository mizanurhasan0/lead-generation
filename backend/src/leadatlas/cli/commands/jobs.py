"""``leadatlas jobs list | show | cancel | resume`` (07 §13.1)."""

from typing import Annotated

import typer

from leadatlas.cli import params as p
from leadatlas.cli.exits import ExitCode
from leadatlas.cli.flow import run_and_report, should_embed
from leadatlas.cli.jobref import resolve_job
from leadatlas.cli.options import default_out
from leadatlas.cli.render import short_id
from leadatlas.cli.render_jobs import job_json, job_lines, jobs_table
from leadatlas.cli.runtime import run_async
from leadatlas.cli.specs import OutputArgs, output_plan, with_own_default
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import Conflict, ExportProfile, JobStatus, PageRequest

JobArg = Annotated[str, typer.Argument(help="Job UUID or a unique prefix of 8+ hex characters.")]

jobs_app = typer.Typer(help="List, inspect, cancel and resume jobs.", no_args_is_help=True)


async def _list(state: AppState, limit: int) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        page = await rt.jobs.list(PageRequest(limit=limit))
    if state.json:
        state.result_json({"jobs": [job_json(j) for j in page.items]})
    else:
        for line in jobs_table(page.items):
            state.result(line)
    return ExitCode.OK


@jobs_app.command("list")
def list_jobs(
    ctx: typer.Context,
    limit: Annotated[int, typer.Option("--limit", min=1, max=200)] = 20,
) -> int:
    """Recent jobs: short id, status, stage, places, created, name."""
    return run_async(_list(app_state(ctx), limit))


async def _show(state: AppState, ref: str, show_error: bool) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        job = await resolve_job(rt.jobs, ref)
    if state.json:
        state.result_json(job_json(job, show_error=show_error))
    else:
        for line in job_lines(job, show_error=show_error):
            state.result(line)
    return ExitCode.OK


@jobs_app.command("show")
def show(
    ctx: typer.Context,
    job: JobArg,
    show_error: Annotated[bool, typer.Option("--show-error", help="Print Job.error.")] = False,
) -> int:
    """One job: spec summary, status, stop reason, progress, timestamps."""
    return run_async(_show(app_state(ctx), job, show_error))


async def _cancel(state: AppState, ref: str) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        job = await resolve_job(rt.jobs, ref)
        try:
            job = await rt.job_service.cancel(job.id)
        except Conflict:
            state.warn(f"Job {short_id(job)} is {job.status.value}; nothing to cancel")
            return ExitCode.FAILURE
    done = job.status is JobStatus.CANCELLED
    text = "cancelled" if done else "cancel requested"
    state.result(f"Job {short_id(job)} {text}")
    state.result_json({"job_id": str(job.id), "status": job.status.value, "cancelled": done})
    return ExitCode.OK


@jobs_app.command("cancel")
def cancel(ctx: typer.Context, job: JobArg) -> int:
    """Request a cooperative cancel."""
    return run_async(_cancel(app_state(ctx), job))


async def _resume(state: AppState, ref: str, out: OutputArgs) -> int:
    plan = output_plan(out)
    async with state.factories.runtime(state.settings()) as rt:
        job = await resolve_job(rt.jobs, ref)
        if plan.enabled and plan.path is None:
            plan = with_own_default(plan, default_out(job.spec.name, short_id(job), plan.fmt))
        if job.status is not JobStatus.RUNNING:
            try:
                job = await rt.job_service.resume(job.id)
            except Conflict:
                state.warn(f"Job {short_id(job)} is {job.status.value}; it cannot be resumed")
                return ExitCode.FAILURE
        embed = await should_embed(rt, state)
        return await run_and_report(rt, state, job, plan, embed=embed)


@jobs_app.command("resume")
def resume(  # noqa: PLR0913, PLR0917 - Typer maps each option to one parameter
    ctx: typer.Context,
    job: JobArg,
    out: p.Out = None,
    fmt: p.Format = None,
    profile: p.Profile = ExportProfile.COMPACT,
    include_out_of_area: p.IncludeOutOfArea = False,
    overwrite: p.Overwrite = False,
    no_export: p.NoExport = False,
) -> int:
    """Resume a partial, failed, cancelled or interrupted job in-process, then export."""
    args = OutputArgs(out, fmt, profile, include_out_of_area, overwrite, no_export)
    return run_async(_resume(app_state(ctx), job, args))
