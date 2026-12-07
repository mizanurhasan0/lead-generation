"""Run or observe a job in-process, export its leads and summarise (07 §15 steps 5-10).

The CLI uses exactly the calls the API uses (``JobService``) plus ``JobRunner.run`` as an
embedded worker; it decides only who runs the job, never how.
"""

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime
from typing import Final

import structlog

from leadatlas.cli.exits import STATUS_EXIT, ExitCode
from leadatlas.cli.options import OutputPlan
from leadatlas.cli.progress import ProgressPrinter
from leadatlas.cli.render import OutputInfo, RunSummary, export_failure, summary_json, summary_lines
from leadatlas.cli.runtime import CliRuntime, Interrupts
from leadatlas.cli.state import AppState
from leadatlas.cli.stats import StatsTap
from leadatlas.domain import (
    Conflict,
    Job,
    JobId,
    JobStatus,
    LeadFilter,
    NotFound,
    Progress,
    StorageError,
)
from leadatlas.export import write_export_to_path

WORKER_ALIVE_S: Final = 120.0
"""A worker heartbeat younger than this means a worker is running (06 B6)."""
STALL_WARN_S: Final = 120.0
"""While only observing, a job unchanged for this long gets a warning."""
TERMINAL: Final = frozenset(
    {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}
)

_log = structlog.get_logger(__name__)


async def worker_alive(rt: CliRuntime) -> bool:
    """Whether a worker heartbeat is younger than 120 s (07-CR7)."""
    seen = await rt.health.last_worker_seen()
    return seen is not None and (rt.clock.now() - seen).total_seconds() < WORKER_ALIVE_S


async def should_embed(rt: CliRuntime, state: AppState) -> bool:
    """Run the job here only when allowed and no worker is alive (one orchestrator per job)."""
    if not rt.settings.cli_embedded_worker:
        state.notice("embedded worker disabled; observing")
        return False
    if await worker_alive(rt):
        state.notice("a worker is running; observing")
        return False
    return True


@dataclass(frozen=True, slots=True)
class Watched:
    """How the watch loop ended."""

    job: Job
    runner_failed: bool
    interrupted: bool
    started: datetime


async def _get(rt: CliRuntime, job_id: JobId) -> Job:
    job = await rt.jobs.get(job_id)
    if job is None:
        msg = f"job {job_id} disappeared"
        raise NotFound(msg)
    return job


async def _request_cancel(rt: CliRuntime, state: AppState, job_id: JobId) -> None:
    state.warn("Cancelling… (Ctrl-C again to quit now)")
    try:
        await rt.job_service.cancel(job_id)
    except Conflict:
        _log.info("cli.cancel_conflict", job_id=str(job_id))


@dataclass(slots=True)
class _StallWatch:
    """Warns once per quiet stretch of a job some other process is expected to run."""

    changed: datetime
    seen: tuple[JobStatus, Progress] | None = None
    warned: bool = False

    async def check(
        self, rt: CliRuntime, state: AppState, job: Job, printer: ProgressPrinter
    ) -> None:
        now = rt.clock.now()
        current = (job.status, job.progress)
        if current != self.seen:
            self.seen, self.changed, self.warned = current, now, False
            return
        quiet_s = (now - self.changed).total_seconds()
        if self.warned or quiet_s < STALL_WARN_S:
            return
        self.warned = True
        worker = (
            "a worker heartbeat is current"
            if await worker_alive(rt)
            else f"no worker heartbeat in the last {WORKER_ALIVE_S:.0f} s (is a worker running?)"
        )
        printer.close()  # start on a fresh line after a redrawn one
        state.warn(
            f"Warning: job {job.id} made no progress for {quiet_s:.0f} s; {worker}. "
            "Still waiting (Ctrl-C to cancel)."
        )


async def watch(
    rt: CliRuntime, state: AppState, job: Job, *, embed: bool, interrupts: Interrupts
) -> Watched:
    """Start the runner when ``embed``, then poll the job row until it is terminal."""
    started = rt.clock.now()
    printer = ProgressPrinter(
        enabled=not state.quiet, redraw=state.factories.stderr_is_tty() and not state.json
    )
    task = asyncio.create_task(rt.runner.run(job.id)) if embed else None
    cancel_sent = False
    stall = _StallWatch(started) if task is None else None
    try:
        while True:
            if interrupts.requested and not cancel_sent:
                cancel_sent = True
                await _request_cancel(rt, state, job.id)
            job = await _get(rt, job.id)
            printer.update(job, rt.clock.now())
            runner_done = task is None or task.done()
            if (job.status in TERMINAL and runner_done) or (task is not None and task.done()):
                break
            if stall is not None:
                await stall.check(rt, state, job, printer)
            await rt.clock.sleep(rt.settings.cli_progress_interval_s)
    finally:
        printer.close()
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    failed = task is not None and not task.cancelled() and task.exception() is not None
    if failed and task is not None:
        _log.error("cli.runner_failed", job_id=str(job.id), error=type(task.exception()).__name__)
    return Watched(await _get(rt, job.id), failed, cancel_sent, started)


async def export_job(
    rt: CliRuntime, state: AppState, job: Job, plan: OutputPlan
) -> tuple[StatsTap, OutputInfo | None, bool]:
    """Export the job's leads through a ``StatsTap``; returns (tap, output, export_failed)."""
    flt = LeadFilter(job_id=job.id, in_area=None if plan.include_out_of_area else True)
    tap = StatsTap(rt.businesses.stream(flt))
    if not plan.enabled or plan.path is None:
        await tap.drain()
        return tap, None, False
    try:
        result = await write_export_to_path(
            rt.exporter, plan.path, tap.stream(), plan.fmt, plan.profile, overwrite=plan.overwrite
        )
    except (OSError, StorageError) as exc:
        state.warn(export_failure(exc, plan.path))
        return tap, None, True
    return tap, OutputInfo(plan.path, plan.fmt, plan.profile, result), False


async def run_and_report(
    rt: CliRuntime, state: AppState, job: Job, plan: OutputPlan, *, embed: bool
) -> int:
    """Watch the job, export, print the summary and return the exit code (07 §15)."""
    interrupts = state.factories.interrupts()
    with interrupts.install():
        watched = await watch(rt, state, job, embed=embed, interrupts=interrupts)
    job = watched.job
    out_plan = plan if not watched.runner_failed else _disabled(plan)
    tap, output, export_failed = await export_job(rt, state, job, out_plan)
    end = job.finished_at or rt.clock.now()
    began = job.started_at or watched.started
    summary = RunSummary(job, (end - began).total_seconds(), tap.stats, output)
    if state.json:
        state.result_json(summary_json(summary))
    else:
        for line in summary_lines(summary):
            state.result(line)
    if watched.interrupted:
        return ExitCode.CANCELLED
    if watched.runner_failed or export_failed:
        return ExitCode.FAILURE
    return STATUS_EXIT.get(job.status, ExitCode.FAILURE)


def _disabled(plan: OutputPlan) -> OutputPlan:
    return OutputPlan(
        plan.path, plan.fmt, plan.profile, plan.include_out_of_area, plan.overwrite, False
    )
