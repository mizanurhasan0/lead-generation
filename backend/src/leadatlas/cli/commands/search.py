"""``leadatlas search`` and ``leadatlas estimate`` (07 §13.1, §14.1, §15)."""

import typer

from leadatlas.cli import params as p
from leadatlas.cli.exits import ExitCode, UsageProblem
from leadatlas.cli.flow import run_and_report, should_embed
from leadatlas.cli.options import OutputPlan, default_out
from leadatlas.cli.render import estimate_json, estimate_lines, short_id
from leadatlas.cli.runtime import run_async
from leadatlas.cli.specs import OutputArgs, SearchArgs, build_spec, output_plan, with_own_default
from leadatlas.cli.state import AppState, app_state
from leadatlas.domain import CollectMode, EnrichMode, ExportProfile, JobSpec


def _confirm(state: AppState) -> bool:
    if not state.factories.stdin_is_interactive():
        raise UsageProblem("refusing to prompt; pass --yes")
    return typer.confirm("Start?", default=False, err=True)


async def _search(state: AppState, spec: JobSpec, plan: OutputPlan, *, yes: bool) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        estimate = await rt.job_service.estimate(spec)
        for line in estimate_lines(estimate, spec):
            state.warn(line)
        if not yes and not _confirm(state):
            state.warn("Not started.")
            return ExitCode.CANCELLED
        job = await rt.job_service.create(spec, created_by=None)
        state.notice(f"Job {short_id(job)} created")
        if plan.enabled and plan.path is None:
            plan = with_own_default(plan, default_out(spec.name, short_id(job), plan.fmt))
        embed = await should_embed(rt, state)
        return await run_and_report(rt, state, job, plan, embed=embed)


def search(  # noqa: PLR0913, PLR0917 - Typer maps each option to one parameter
    ctx: typer.Context,
    keywords: p.Keywords = None,
    keywords_file: p.KeywordsFile = None,
    city: p.City = None,
    country: p.Country = None,
    center: p.Center = None,
    radius: p.Radius = None,
    bbox: p.BBoxOpt = None,
    language: p.Language = "en",
    mode: p.Mode = CollectMode.HYBRID,
    enrich: p.Enrich = EnrichMode.KEY_PAGES,
    verify_emails: p.VerifyEmails = True,
    tech: p.Tech = True,
    max_results: p.MaxResults = None,
    max_duration: p.MaxDuration = "1h",
    grid_cell_km: p.GridCellKm = None,
    grid_max_depth: p.GridMaxDepth = 4,
    grid_saturation: p.GridSaturation = 100,
    grid_max_cells: p.GridMaxCells = 400,
    strict_clip: p.StrictClip = True,
    score_profile: p.ScoreProfile = "default",
    name: p.Name = None,
    out: p.Out = None,
    fmt: p.Format = None,
    profile: p.Profile = ExportProfile.COMPACT,
    include_out_of_area: p.IncludeOutOfArea = False,
    overwrite: p.Overwrite = False,
    no_export: p.NoExport = False,
    yes: p.Yes = False,
) -> int:
    """Estimate, confirm, run a job in-process, export the leads and print a summary."""
    state = app_state(ctx)
    args = SearchArgs(
        keywords or [], keywords_file, city, country, center, radius, bbox, language, mode,
        enrich, verify_emails, tech, max_results, max_duration, grid_cell_km, grid_max_depth,
        grid_saturation, grid_max_cells, strict_clip, score_profile, name,
    )  # fmt: skip
    spec = build_spec(args)
    plan = output_plan(OutputArgs(out, fmt, profile, include_out_of_area, overwrite, no_export))
    return run_async(_search(state, spec, plan, yes=yes))


async def _estimate(state: AppState, spec: JobSpec) -> int:
    async with state.factories.runtime(state.settings()) as rt:
        estimate = await rt.job_service.estimate(spec)
    if state.json:
        state.result_json(estimate_json(estimate))
    else:
        for line in estimate_lines(estimate, spec):
            state.result(line)
    return ExitCode.OK


def estimate(  # noqa: PLR0913, PLR0917 - Typer maps each option to one parameter
    ctx: typer.Context,
    keywords: p.Keywords = None,
    keywords_file: p.KeywordsFile = None,
    city: p.City = None,
    country: p.Country = None,
    center: p.Center = None,
    radius: p.Radius = None,
    bbox: p.BBoxOpt = None,
    language: p.Language = "en",
    mode: p.Mode = CollectMode.HYBRID,
    enrich: p.Enrich = EnrichMode.KEY_PAGES,
    verify_emails: p.VerifyEmails = True,
    tech: p.Tech = True,
    max_results: p.MaxResults = None,
    max_duration: p.MaxDuration = "1h",
    grid_cell_km: p.GridCellKm = None,
    grid_max_depth: p.GridMaxDepth = 4,
    grid_saturation: p.GridSaturation = 100,
    grid_max_cells: p.GridMaxCells = 400,
    strict_clip: p.StrictClip = True,
    score_profile: p.ScoreProfile = "default",
    name: p.Name = None,
) -> int:
    """Print the plan estimate only; nothing is persisted."""
    state = app_state(ctx)
    args = SearchArgs(
        keywords or [], keywords_file, city, country, center, radius, bbox, language, mode,
        enrich, verify_emails, tech, max_results, max_duration, grid_cell_km, grid_max_depth,
        grid_saturation, grid_max_cells, strict_clip, score_profile, name,
    )  # fmt: skip
    return run_async(_estimate(state, build_spec(args)))
