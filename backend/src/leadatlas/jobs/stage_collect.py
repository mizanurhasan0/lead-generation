"""Collect stage (06 A4.4): the worker loop over claimed cells.

``google_search_concurrency`` workers share one ``RunContext``. A worker that finds no pending
cell while others are still in flight waits for one of them to finish, because a running cell
may still split into new pending cells.
"""

import asyncio

import structlog

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    CellStatus,
    JobId,
    JobStage,
    PlaceCollector,
    StopReason,
)
from leadatlas.jobs.cell_process import CellProcessor, finish
from leadatlas.jobs.context import ErrorBudget, RunContext
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.ingest import CellTally
from leadatlas.jobs.lease import lease_lost
from leadatlas.reliability import DriftCounter

UNFINISHED_AFTER_BUDGET = (CellStatus.RUNNING, CellStatus.BLOCKED, CellStatus.FAILED)

_log = structlog.get_logger(__name__)


async def run_collect(deps: Deps, ctx: RunContext) -> None:
    """Search every pending cell with ``collectors[spec.collect_mode]``."""
    collector = deps.collectors[ctx.spec.collect_mode]
    ctx.drift = DriftCounter.from_settings(JobStage.COLLECTING, deps.settings)
    ctx.errors = ErrorBudget(
        deps.settings.error_budget_consecutive, deps.settings.error_budget_total
    )
    ctx.blocked_streak = 0
    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(deps.settings.google_search_concurrency):
                group.create_task(_worker(deps, ctx, collector))
    except BaseException:
        await record_drift(deps, ctx.job.id, ctx.drift, best_effort=True)
        raise
    await record_drift(deps, ctx.job.id, ctx.drift, best_effort=False)


async def record_drift(
    deps: Deps, job_id: JobId, counter: DriftCounter, *, best_effort: bool
) -> None:
    """Write the stage's drift sample, also when a hard stop or an exception ended the stage.

    While such an outcome is in flight (``best_effort``) a failed write is logged and the
    stage's own outcome stands. After a stage that ended well the write is part of the stage:
    its failure fails the job like any other unexpected exception (06 A4.11).

    Nothing is written once the task's lease was lost: another worker owns the job then.
    """
    if lease_lost():
        return
    try:
        await deps.drift.record_job(job_id, counter)
    except Exception:
        if not best_effort:
            raise
        _log.error("drift.record_failed", exc_info=True)


async def _worker(deps: Deps, ctx: RunContext, collector: PlaceCollector) -> None:
    while True:
        if ctx.stop.stage_stopped():
            return
        if ctx.budget.exhausted():
            await _skip_remaining(deps, ctx)
            return
        if await deps.jobs.is_cancel_requested(ctx.job.id):
            ctx.stop.request(StopReason.CANCELLED, scope="job", hard=True)
            return
        seen = ctx.finished_cells
        claimed = await deps.jobs.claim_next_cell(ctx.job.id)
        if claimed is None:
            if ctx.finished_cells != seen:
                continue  # a cell finished during the claim and may have added children
            if ctx.inflight == 0:
                return
            async with ctx.cell_finished:
                await ctx.cell_finished.wait()
            continue
        keyword, cell = claimed
        ctx.inflight += 1
        try:
            with structlog.contextvars.bound_contextvars(
                cell_id=str(cell.id), keyword=keyword, target=TARGET_GOOGLE_SEARCH
            ):
                await CellProcessor(deps, ctx, collector, keyword, cell).run()
        finally:
            ctx.inflight -= 1
            ctx.finished_cells += 1
            async with ctx.cell_finished:
                ctx.cell_finished.notify_all()


async def _skip_remaining(deps: Deps, ctx: RunContext) -> None:
    """Budget exhausted: every pending cell becomes ``SKIPPED`` (never reported ``DONE``)."""
    skipped = 0
    while (claimed := await deps.jobs.claim_next_cell(ctx.job.id)) is not None:
        keyword, cell = claimed
        await finish(deps, ctx, keyword, cell, CellStatus.SKIPPED, CellTally())
        skipped += 1
    counts = await deps.jobs.get_counts(ctx.job.id)
    unfinished = any(counts.cell_count(status) for status in UNFINISHED_AFTER_BUDGET)
    if skipped or unfinished:
        _log.info("collect.max_results", skipped=skipped)
        ctx.stop.request(StopReason.MAX_RESULTS, scope="stage")
