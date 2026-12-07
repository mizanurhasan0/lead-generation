"""``leadatlas export``: export stored leads without running a job (07 §13.1, §6.4)."""

from typing import Annotated

import typer
from pydantic import ValidationError

from leadatlas.cli import params as p
from leadatlas.cli.exits import ExitCode, UsageProblem
from leadatlas.cli.jobref import resolve_job
from leadatlas.cli.options import OutputPlan, default_out, validation_problem
from leadatlas.cli.render import OutputInfo, export_failure, size_text, stats_json, thousands
from leadatlas.cli.runtime import CliRuntime, run_async
from leadatlas.cli.specs import OutputArgs, output_plan, with_path
from leadatlas.cli.state import AppState, app_state
from leadatlas.cli.stats import StatsTap
from leadatlas.domain import ExportProfile, LeadFilter, StorageError, WebsiteKind
from leadatlas.export import write_export_to_path

ALL_SUFFIX = "all"


async def _filter(rt: CliRuntime, job_ref: str | None, fields: dict[str, object]) -> LeadFilter:
    if job_ref is not None:
        job = await resolve_job(rt.jobs, job_ref)
        fields["job_id"] = job.id
    try:
        return LeadFilter.model_validate(fields)
    except ValidationError as exc:
        raise validation_problem(exc) from exc


def _plan_path(plan: OutputPlan, name: str | None, suffix: str) -> OutputPlan:
    """The plan with its default file; an existing file there needs ``--overwrite`` (07 §13)."""
    if plan.path is not None:
        return plan
    return with_path(plan, default_out(name, suffix, plan.fmt))


async def _export(
    state: AppState, job_ref: str | None, fields: dict[str, object], out: OutputArgs
) -> int:
    plan = output_plan(out)
    async with state.factories.runtime(state.settings()) as rt:
        flt = await _filter(rt, job_ref, fields)
        if flt.job_id is not None:
            job = await rt.jobs.get(flt.job_id)
            name = None if job is None else job.spec.name
            plan = _plan_path(plan, name, flt.job_id.hex[:8])
        else:
            plan = _plan_path(plan, None, ALL_SUFFIX)
        if plan.path is None:  # pragma: no cover - _plan_path always fills it
            raise UsageProblem("--out is required")
        tap = StatsTap(rt.businesses.stream(flt))
        try:
            result = await write_export_to_path(
                rt.exporter,
                plan.path,
                tap.stream(),
                plan.fmt,
                plan.profile,
                overwrite=plan.overwrite,
            )
        except (OSError, StorageError) as exc:
            state.warn(export_failure(exc, plan.path))
            return ExitCode.FAILURE
    _report(state, OutputInfo(plan.path, plan.fmt, plan.profile, result), tap)
    return ExitCode.OK


def _report(state: AppState, info: OutputInfo, tap: StatsTap) -> None:
    """The output line, and the same as one JSON object."""
    result = info.result
    state.result(
        f"Output     {info.path}  ({info.fmt.value}, {info.profile.value}, "
        f"{thousands(result.rows)} rows, {size_text(result.size_bytes)})"
    )
    state.result_json(
        {
            "output": {
                "path": str(info.path),
                "format": info.fmt.value,
                "profile": info.profile.value,
                "rows": result.rows,
                "size_bytes": result.size_bytes,
                "sha256": result.sha256,
            },
            "rates": stats_json(tap.stats),
        }
    )


def export(  # noqa: PLR0913, PLR0917 - Typer maps each option to one parameter
    ctx: typer.Context,
    job: Annotated[str | None, typer.Option("--job", help="Export the leads of one job.")] = None,
    all_leads: Annotated[
        bool, typer.Option("--all", help="Export the in-area leads of every job.")
    ] = False,
    has_email: Annotated[bool, typer.Option("--has-email")] = False,
    has_phone: Annotated[bool, typer.Option("--has-phone")] = False,
    min_score: Annotated[int | None, typer.Option("--min-score")] = None,
    min_rating: Annotated[float | None, typer.Option("--min-rating")] = None,
    min_reviews: Annotated[int | None, typer.Option("--min-reviews")] = None,
    website_kind: Annotated[
        list[WebsiteKind] | None, typer.Option("--website-kind", help="Repeatable.")
    ] = None,
    out: p.Out = None,
    fmt: p.Format = None,
    profile: p.Profile = ExportProfile.COMPACT,
    include_out_of_area: p.IncludeOutOfArea = False,
    overwrite: p.Overwrite = False,
) -> int:
    """Export stored leads without running a job: in-area leads by default (07 section 13)."""
    if (job is None) == (not all_leads):
        raise UsageProblem("give exactly one of --job or --all")
    fields: dict[str, object] = {
        "has_email": True if has_email else None,
        "has_phone": True if has_phone else None,
        "min_score": min_score,
        "min_rating": min_rating,
        "min_reviews": min_reviews,
        "website_kind": frozenset(website_kind) if website_kind else None,
    }
    if not include_out_of_area:
        # The default export filter is in-area. With --job that is the job's own result; with
        # --all (no job) it spans every job a lead is linked to (W2-3).
        fields["in_area"] = True
    state = app_state(ctx)
    args = OutputArgs(out, fmt, profile, include_out_of_area, overwrite)
    return run_async(_export(state, job, fields, args))
