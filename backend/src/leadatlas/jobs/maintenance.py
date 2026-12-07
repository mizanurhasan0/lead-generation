"""Startup recovery and the periodic maintenance tick of the worker (06 A6, A7.5 step 3).

Recovery repairs jobs whose task was lost: a ``RUNNING`` job without a live ``run_job`` task
gets its running cells reset and a new task; a ``PENDING`` job without one is enqueued.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

import structlog

from leadatlas.domain import Clock, HealthRepo, JobRepo, JobStatus, Settings
from leadatlas.jobs.queue import QueueBackend
from leadatlas.jobs.service import TASK_RUN_JOB, run_job_key

PENDING_REPAIR_AGE_S = 30.0
"""The periodic repair enqueues a ``PENDING`` job only once it is this old (06 A6 step 3)."""

type Chore = Callable[[], Awaitable[object]]

_log = structlog.get_logger(__name__)


@dataclass(slots=True)
class Maintenance:
    """Recovery and housekeeping for one worker process.

    ``chores`` are extra periodic callables wired by ``bootstrap`` (canary scheduling, breaker
    sweep, export file cleanup); each runs in its own error boundary.
    """

    jobs: JobRepo
    queue: QueueBackend
    health: HealthRepo
    clock: Clock
    settings: Settings
    worker_id: str
    chores: Sequence[tuple[str, Chore]] = field(default_factory=tuple)

    async def recover_on_start(self) -> int:
        """Release orphaned leases (single worker) and repair every unfinished job."""
        if self.settings.queue_single_worker:
            released = await self.queue.release_orphans(self.worker_id)
            if released:
                _log.warning("queue.orphans_released", count=released)
        return await self.repair(pending_min_age_s=0.0)

    async def repair(self, *, pending_min_age_s: float = PENDING_REPAIR_AGE_S) -> int:
        """Enqueue ``run_job`` for unfinished jobs without a live task; return how many."""
        now = self.clock.now()
        enqueued = 0
        for job in await self.jobs.list_unfinished():
            key = run_job_key(job.id)
            if await self.queue.has_live(key):
                continue
            if job.status is JobStatus.PENDING:
                if now - job.created_at < timedelta(seconds=pending_min_age_s):
                    continue
            else:
                reset = await self.jobs.reset_running_cells(job.id)
                _log.warning("job.recovered", job_id=str(job.id), reset_cells=reset)
            await self.queue.enqueue(TASK_RUN_JOB, {"job_id": str(job.id)}, dedup_key=key)
            enqueued += 1
        return enqueued

    async def touch(self) -> None:
        """Write this worker's heartbeat row."""
        await self.health.touch_worker(self.worker_id, self.clock.now())

    async def tick(self) -> None:
        """One maintenance round; every step has its own error boundary."""
        retention = timedelta(seconds=self.settings.queue_done_retention_s)
        steps: list[tuple[str, Chore]] = [
            ("heartbeat", self.touch),
            ("repair", self.repair),
            ("purge", lambda: self.queue.purge_done(self.clock.now() - retention)),
            *self.chores,
        ]
        for name, step in steps:
            try:
                await step()
            except Exception:  # boundary: one chore must not stop the others
                _log.error("maintenance.failed", step=name, exc_info=True)
