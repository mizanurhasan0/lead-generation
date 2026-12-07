"""``JobRunner.run(job_id)``: stage sequencing, watchers, exception boundary, finish (06 A4.2).

First run, crash recovery and resume use this one code path: every stage is idempotent and
all durable state is in the database (06 D1).
"""

import asyncio
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import (
    Job,
    JobCounts,
    JobId,
    JobStage,
    JobStatus,
    StopReason,
)
from leadatlas.jobs.aio import cancel_and_wait
from leadatlas.jobs.context import ResultBudget, RunContext, StopController
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.events import publish_safely, status_signal
from leadatlas.jobs.finish import FinalStatus, error_text, final_status, unwrap
from leadatlas.jobs.lease import lease_lost
from leadatlas.jobs.progress import ProgressTracker
from leadatlas.jobs.stages import STAGES, Stage, skip_reason
from leadatlas.jobs.watchers import cancel_watch, deadline_watch

CANCEL_WAIT_S = 15.0
"""How long cancelled stage tasks get to end before they are abandoned (06 A4.2 step 6)."""
TERMINAL = frozenset(
    {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}
)

_log = structlog.get_logger(__name__)


class JobRunner:
    """Runs one job to a final status; safe to call again for the same job (idempotent)."""

    def __init__(self, deps: Deps) -> None:
        self._deps = deps

    async def run(self, job_id: JobId) -> None:
        """Run ``job_id`` unless it is missing or already finished."""
        with structlog.contextvars.bound_contextvars(job_id=str(job_id)):
            job = await self._claim(job_id)
            if job is not None:
                await self._run(job)

    async def _claim(self, job_id: JobId) -> Job | None:
        """The job, ``RUNNING``; ``None`` when there is nothing to run (06 A4.2 steps 1, 2).

        A lost compare-and-set means another actor moved the job: re-read and decide again.
        """
        jobs = self._deps.jobs
        while True:
            job = await jobs.get(job_id)
            if job is None:
                _log.warning("job.missing")
                return None
            if job.status in TERMINAL:
                _log.info("job.duplicate_delivery", status=job.status)
                return None
            if job.status is JobStatus.RUNNING:
                return job
            if await jobs.transition(
                job_id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING
            ):
                await publish_safely(
                    self._deps.signals, status_signal(job_id, JobStatus.RUNNING, None, None)
                )
                return await jobs.get(job_id)

    async def _run(self, job: Job) -> None:
        deps = self._deps
        reset = await deps.jobs.reset_running_cells(job.id)
        counts = await deps.jobs.get_counts(job.id)
        started = deps.clock.now()
        tracker = ProgressTracker(
            job.id,
            deps.jobs,
            deps.signals,
            deps.clock,
            deps.settings.progress_min_interval_s,
            job.progress,
        )
        tracker.sync_counts(counts)
        limit = job.spec.max_results
        ctx = RunContext(
            job=job,
            spec=job.spec,
            deadline_at=started + timedelta(seconds=job.spec.max_duration_s),
            stop=StopController(deps.clock),
            progress=tracker,
            budget=ResultBudget(None if limit is None else limit - counts.results_in_area),
            area=job.area,
        )
        _log.info("job.started", reset_cells=reset, remaining=ctx.budget.remaining)
        scoring = asyncio.Event()  # set once scoring began: the deadline then only sets the status
        deadline = asyncio.ensure_future(deadline_watch(deps, ctx, scoring))
        cancel = asyncio.ensure_future(cancel_watch(deps, ctx))
        try:
            await self._stages(ctx, scoring)
            await self._finish(ctx, started)
        except asyncio.CancelledError:
            if lease_lost():
                # Another worker owns the task now and is collecting these cells: only local
                # resources are released, no row is touched.
                _log.error("job.lease_lost")
                await self._close_browsers()
            else:
                await self._shutdown_cleanup(ctx)
            raise
        except Exception as exc:  # boundary: the whole run (06 A4.11)
            await self._fail(ctx, unwrap(exc))
        finally:
            for watcher in (deadline, cancel):
                watcher.cancel()
            await asyncio.gather(deadline, cancel, return_exceptions=True)
            await tracker.aclose()

    async def _stages(self, ctx: RunContext, scoring: asyncio.Event) -> None:
        for stage in STAGES:
            reason = skip_reason(ctx, stage.stage)
            if reason is not None:
                _log.info("stage.skipped", stage=stage.stage, reason=reason)
                continue
            if stage.stage is JobStage.SCORING:
                scoring.set()  # from here on the deadline decides the status only
            ctx.stop.begin_stage()
            await ctx.progress.flush(stage.stage)
            with structlog.contextvars.bound_contextvars(stage=stage.stage.value):
                _log.info("stage.started")
                await self._run_stage(ctx, stage)

    async def _run_stage(self, ctx: RunContext, stage: Stage) -> None:
        clock = self._deps.clock
        work = asyncio.ensure_future(stage.run(self._deps, ctx))
        # Scoring runs after every stop except a cancel (01 section 6 step 5), so a hard
        # deadline stop that is still set must not cancel it.
        scoring = stage.stage is JobStage.SCORING
        stopper = ctx.stop.wait_cancelled() if scoring else ctx.stop.wait_hard()
        hard = asyncio.ensure_future(stopper)
        try:
            await asyncio.wait({work, hard}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError:
            await cancel_and_wait([work, hard], clock, CANCEL_WAIT_S)
            raise
        hard.cancel()
        await asyncio.gather(hard, return_exceptions=True)
        if not work.done():
            _log.warning("stage.hard_stop", reason=ctx.stop.hard_reason)
            abandoned = await cancel_and_wait([work], clock, CANCEL_WAIT_S)
            if abandoned:
                _log.error("stage.abandoned", tasks=len(abandoned))
            await self._close_browsers()
        if work.done() and not work.cancelled():
            work.result()  # re-raise the stage's own exception

    async def _finish(self, ctx: RunContext, started: datetime) -> None:
        deps, job_id = self._deps, ctx.job.id
        await self._observe_cancel(ctx)
        await ctx.progress.flush()
        await deps.jobs.reset_running_cells(job_id)
        counts = await deps.jobs.get_counts(job_id)
        ctx.progress.sync_counts(counts)
        stage_before = ctx.progress.stage
        final = self._final_status(ctx, counts)
        if final.status in {JobStatus.COMPLETED, JobStatus.PARTIAL}:
            ctx.progress.stage = JobStage.DONE
        await ctx.progress.flush()
        # That flush can wait a while: a stop that arrived meanwhile is still the last word
        # before the status is written.
        await self._observe_cancel(ctx)
        final = self._final_status(ctx, counts)
        if final.status is JobStatus.CANCELLED and ctx.progress.stage is JobStage.DONE:
            ctx.progress.stage = stage_before  # a cancelled job's stage stays where it stopped
            await ctx.progress.flush()
        moved = await deps.jobs.transition(
            job_id,
            expected=frozenset({JobStatus.RUNNING}),
            to=final.status,
            stop_reason=final.stop_reason,
            error=final.error,
        )
        if not moved:
            _log.warning("job.finish_lost", status=final.status)
            return
        await publish_safely(
            deps.signals, status_signal(job_id, final.status, final.stop_reason, final.error)
        )
        level = _log.info if final.status is JobStatus.COMPLETED else _log.warning
        level(
            "job.finished",
            status=final.status,
            stop_reason=final.stop_reason,
            duration_ms=int((deps.clock.now() - started) / timedelta(milliseconds=1)),
            cells=dict(counts.cells),
            results=counts.results_total,
            errors=dict(ctx.counters),
        )

    async def _observe_cancel(self, ctx: RunContext) -> None:
        """Raise ``CANCELLED`` when the job's cancel flag is set."""
        if await self._deps.jobs.is_cancel_requested(ctx.job.id):
            ctx.stop.request(StopReason.CANCELLED, scope="job", hard=True)

    @staticmethod
    def _final_status(ctx: RunContext, counts: JobCounts) -> FinalStatus:
        """The finish table over the stops raised so far and the counted rows."""
        return final_status(
            ctx.stop.first_reason, cancelled=ctx.stop.raised(StopReason.CANCELLED), counts=counts
        )

    async def _fail(self, ctx: RunContext, exc: BaseException) -> None:
        deps, job_id = self._deps, ctx.job.id
        error = error_text(exc)
        _log.error("job.failed", error=error, exc_info=exc)
        try:
            await ctx.progress.flush()
            await deps.jobs.reset_running_cells(job_id)
            await self._close_browsers()
            moved = await deps.jobs.transition(
                job_id, expected=frozenset({JobStatus.RUNNING}), to=JobStatus.FAILED, error=error
            )
        except Exception as cleanup:  # the queue retries the task with the original error
            _log.error("job.fail_cleanup_failed", exc_info=True)
            raise exc from cleanup
        if moved:
            await publish_safely(deps.signals, status_signal(job_id, JobStatus.FAILED, None, error))

    async def _shutdown_cleanup(self, ctx: RunContext) -> None:
        """Outside cancellation (worker shutdown): leave the job ``RUNNING`` and resumable."""
        deps = self._deps
        _log.warning("job.interrupted")
        try:
            await self._close_browsers()
            if not lease_lost():
                await ctx.progress.flush()
            # The lease can be lost while this cleanup runs (shutdown grace): decide right
            # before the write, so cells the new owner is collecting are never reset.
            if lease_lost():
                _log.error("job.lease_lost", during="shutdown")
                return
            await deps.jobs.reset_running_cells(ctx.job.id)
        except Exception:  # best effort; recovery at the next start repeats the reset
            _log.error("job.interrupt_cleanup_failed", exc_info=True)

    async def _close_browsers(self) -> None:
        for owner in self._deps.browsers:
            try:
                closed = await owner.close_contexts()
            except Exception:  # boundary: one browser owner must not block the others
                _log.error("browser.close_failed", exc_info=True)
                continue
            if closed > 0:
                _log.warning("browser.force_closed", count=closed)
