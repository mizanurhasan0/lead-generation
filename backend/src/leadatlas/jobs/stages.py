"""The pipeline's stage table and the rule for skipping a stage (06 A4.1)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from leadatlas.domain import CollectMode, EnrichMode, JobStage, StopReason
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.stage_collect import run_collect
from leadatlas.jobs.stage_detail import run_detail
from leadatlas.jobs.stage_enrich import run_enrich
from leadatlas.jobs.stage_plan import run_plan
from leadatlas.jobs.stage_score import run_score

type StageFn = Callable[[Deps, RunContext], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Stage:
    """One pipeline stage and the function that runs it."""

    stage: JobStage
    run: StageFn


STAGES = (
    Stage(JobStage.PLANNING, run_plan),
    Stage(JobStage.COLLECTING, run_collect),
    Stage(JobStage.DETAILING, run_detail),
    Stage(JobStage.ENRICHING, run_enrich),
    Stage(JobStage.SCORING, run_score),
)


def skip_reason(ctx: RunContext, stage: JobStage) -> str | None:  # noqa: PLR0911 - per rule
    """Why ``stage`` does not run in this run (stop scopes of 06 A4.1 and the job spec)."""
    stop, spec = ctx.stop, ctx.spec
    if stop.raised(StopReason.CANCELLED):
        return "cancelled"
    if stage is JobStage.SCORING:
        return None
    if stop.raised(StopReason.MAX_DURATION):
        return "max_duration"
    if stage is JobStage.DETAILING:
        if spec.collect_mode is not CollectMode.HYBRID:
            return "collect_mode"
        if stop.raised(StopReason.FORMAT_CHANGED):
            return "format_changed"
    if stage is JobStage.ENRICHING and spec.enrich_mode is EnrichMode.OFF:
        return "enrich_off"
    return None
