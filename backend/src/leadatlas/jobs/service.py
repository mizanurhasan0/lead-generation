"""``JobService``: the only entry point for ``api`` and ``cli`` (06 A2, A6).

Every status change is a compare-and-set through ``JobRepo.transition`` or
``JobRepo.prepare_resume``; a lost race is answered by re-reading the job.
"""

from collections.abc import Sequence

import structlog

from leadatlas.domain import (
    CellRecord,
    Conflict,
    Geocoder,
    GridPlanner,
    Job,
    JobId,
    JobRepo,
    JobSignals,
    JobSpec,
    JobStatus,
    NotFound,
    Page,
    PageRequest,
    PlanEstimate,
    QueueError,
    StopReason,
    TaskQueue,
    UserId,
)
from leadatlas.jobs.events import publish_safely, status_signal

TASK_RUN_JOB = "run_job"
TERMINAL = frozenset(
    {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}
)
CANCEL_ATTEMPTS = 3

_log = structlog.get_logger(__name__)


def run_job_key(job_id: JobId) -> str:
    """The dedup key of a job's ``run_job`` task: one orchestrator per job."""
    return f"{TASK_RUN_JOB}:{job_id}"


class JobService:
    """Create, read, cancel and resume jobs; estimate a plan before creating one."""

    def __init__(
        self,
        jobs: JobRepo,
        queue: TaskQueue,
        signals: JobSignals,
        geocoder: Geocoder,
        planner: GridPlanner,
    ) -> None:
        self._jobs = jobs
        self._queue = queue
        self._signals = signals
        self._geocoder = geocoder
        self._planner = planner

    async def estimate(self, spec: JobSpec) -> PlanEstimate:
        """Resolve the location and estimate cells, searches and duration (nothing stored)."""
        area = await self._geocoder.resolve(spec.location)
        return self._planner.estimate(area, spec)

    async def create(self, spec: JobSpec, created_by: UserId | None = None) -> Job:
        """Store a ``PENDING`` job and enqueue its ``run_job`` task."""
        job = await self._jobs.create(spec, created_by)
        await self._enqueue(job.id)
        await publish_safely(self._signals, status_signal(job.id, job.status, None, None))
        _log.info("job.created", job_id=str(job.id))
        return job

    async def get(self, job_id: JobId) -> Job:
        """The job; ``NotFound`` when it does not exist."""
        job = await self._jobs.get(job_id)
        if job is None:
            msg = f"no job {job_id}"
            raise NotFound(msg)
        return job

    async def list(self, page: PageRequest) -> Page[Job]:
        """Jobs, newest first."""
        return await self._jobs.list(page)

    async def cells(self, job_id: JobId) -> Sequence[CellRecord]:
        """The job's cell rows (``GET /jobs/{id}/cells``)."""
        await self.get(job_id)
        return await self._jobs.list_cells(job_id)

    async def cancel(self, job_id: JobId) -> Job:
        """Cancel a pending job at once, or ask the runner to stop a running one.

        A finished job raises ``Conflict``. A running job is returned still ``RUNNING``; the
        runner moves it to ``CANCELLED`` within about one poll interval.
        """
        for _ in range(CANCEL_ATTEMPTS):
            job = await self.get(job_id)
            if job.status in TERMINAL:
                msg = f"job {job_id} is already finished ({job.status})"
                raise Conflict(msg)
            if job.status is JobStatus.RUNNING:
                await self._jobs.request_cancel(job_id)
                _log.info("job.cancel_requested", job_id=str(job_id))
                return await self.get(job_id)
            moved = await self._jobs.transition(
                job_id,
                expected=frozenset({JobStatus.PENDING}),
                to=JobStatus.CANCELLED,
                stop_reason=StopReason.CANCELLED,
            )
            if moved:
                signal = status_signal(job_id, JobStatus.CANCELLED, StopReason.CANCELLED, None)
                await publish_safely(self._signals, signal)
                _log.info("job.cancelled", job_id=str(job_id))
                return await self.get(job_id)
        msg = f"job {job_id} changed status during cancel; try again"
        raise Conflict(msg)

    async def resume(self, job_id: JobId) -> Job:
        """Move a ``PARTIAL``, ``CANCELLED`` or ``FAILED`` job back to ``PENDING``; enqueue it."""
        job = await self.get(job_id)
        if job.status in {JobStatus.PENDING, JobStatus.RUNNING}:
            msg = "job is already active"
            raise Conflict(msg)
        if job.status is JobStatus.COMPLETED:
            msg = "job is complete"
            raise Conflict(msg)
        if not await self._jobs.prepare_resume(job_id):
            msg = f"job {job_id} cannot be resumed from its current status"
            raise Conflict(msg)
        await self._enqueue(job_id)
        await publish_safely(self._signals, status_signal(job_id, JobStatus.PENDING, None, None))
        _log.info("job.resumed", job_id=str(job_id), previous=job.status)
        return await self.get(job_id)

    async def _enqueue(self, job_id: JobId) -> None:
        """Enqueue ``run_job``; a queue failure leaves the job ``PENDING`` for the repair loop."""
        try:
            await self._queue.enqueue(
                TASK_RUN_JOB, {"job_id": str(job_id)}, dedup_key=run_job_key(job_id)
            )
        except QueueError:
            _log.error("job.enqueue_failed", job_id=str(job_id), exc_info=True)
