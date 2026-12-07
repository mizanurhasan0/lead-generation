"""Per-run state: ``StopController``, ``ResultBudget``, ``ErrorBudget``, ``RunContext`` (A4.1)."""

import asyncio
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

import structlog

from leadatlas.domain import Clock, GeoArea, Job, JobSpec, StopReason
from leadatlas.jobs.progress import ProgressTracker
from leadatlas.reliability import DriftCounter

type StopScope = Literal["stage", "job"]

_log = structlog.get_logger(__name__)


class StopController:
    """Collects stop requests of one run.

    The first reason is kept as the job's ``stop_reason``; later ones are logged and remembered
    in ``reasons``. A stage-scope stop ends the current stage only (``begin_stage`` clears it);
    a job-scope stop ends every later stage too. A hard stop also cancels in-flight work.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.first_reason: StopReason | None = None
        self.reasons: list[StopReason] = []
        self.hard_reason: StopReason | None = None
        self._stage = asyncio.Event()
        self._job = asyncio.Event()
        self._hard = asyncio.Event()
        self._cancelled = asyncio.Event()

    def request(self, reason: StopReason, *, scope: StopScope, hard: bool = False) -> None:
        """Raise ``reason``; idempotent per reason and scope."""
        if self.first_reason is None:
            self.first_reason = reason
            _log.info("stop.requested", reason=reason, scope=scope, hard=hard)
        elif reason not in self.reasons:
            _log.info("stop.later_reason", reason=reason, first=self.first_reason, scope=scope)
        if reason not in self.reasons:
            self.reasons.append(reason)
        self._stage.set()
        if scope == "job":
            self._job.set()
        if hard and not self._hard.is_set():
            self.hard_reason = reason
            self._hard.set()
        if hard and reason is StopReason.CANCELLED:
            self._cancelled.set()

    def raised(self, reason: StopReason) -> bool:
        """Whether ``reason`` was requested at any time during this run."""
        return reason in self.reasons

    def stage_stopped(self) -> bool:
        """A stage- or job-scope stop is active."""
        return self._stage.is_set()

    def job_stopped(self) -> bool:
        """A job-scope stop is active: no later stage may start."""
        return self._job.is_set()

    def begin_stage(self) -> None:
        """Clear the stage flag for the next stage; a job-scope stop stays active."""
        if not self.job_stopped():
            self._stage.clear()

    async def sleep(self, seconds: float) -> bool:
        """Sleep on the clock; ``False`` when a stop was active or arrived during the wait."""
        if self._stage.is_set():
            return False
        if seconds > 0:
            timer = asyncio.ensure_future(self._clock.sleep(seconds))
            waiter = asyncio.ensure_future(self._stage.wait())
            try:
                await asyncio.wait({timer, waiter}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (timer, waiter):
                    task.cancel()
                await asyncio.gather(timer, waiter, return_exceptions=True)
        else:
            await self._clock.sleep(0)
        return not self._stage.is_set()

    async def wait_hard(self) -> None:
        """Return once a hard stop is requested."""
        await self._hard.wait()

    async def wait_cancelled(self) -> None:
        """Return once a hard cancel is requested (the only stop that ends scoring)."""
        await self._cancelled.wait()


class ResultBudget:
    """Unique in-area results the job may still link; ``None`` means unlimited (06 D8).

    ``remaining`` counts linked results only, so ``exhausted`` is final: nothing un-links a
    result. Workers that ingest at the same time each hold one reservation per in-area place,
    from before its first ``await`` until it is linked or given back. The limit is therefore
    never exceeded, and a reservation never looks like a used-up budget to another worker.
    """

    def __init__(self, remaining: int | None) -> None:
        self._remaining = None if remaining is None else max(remaining, 0)
        self._reserved = 0
        self._settled = asyncio.Event()
        self._settled.set()  # a waiter wakes only while it is set: a slot was given back, or
        # no reservation is in flight; taking a slot clears it again

    @property
    def remaining(self) -> int | None:
        """Results still allowed, or ``None`` without a limit."""
        return self._remaining

    def exhausted(self) -> bool:
        """Whether the limit is reached and no further result may be linked."""
        return self._remaining is not None and self._remaining <= 0

    async def reserve(self) -> bool:
        """Hold the slot for one in-area place; ``False`` once the limit is reached.

        Every free slot may be held by places other workers are linking right now. The call
        then waits until one of them is given back and takes that slot, or reports the limit
        once the last one turns out to be linked.
        """
        while not self._take():
            if not self._reserved:
                return False
            await self._settled.wait()
        return True

    def settle(self, *, linked: bool) -> None:
        """End one reservation: it became a linked result, or its slot is free again."""
        if self._remaining is None:
            return
        self._reserved -= 1
        if linked:
            self._remaining -= 1
        if not linked or not self._reserved:
            self._settled.set()  # a slot is free, or nothing is in flight and the count is final

    def _take(self) -> bool:
        if self._remaining is None:
            return True
        if self._remaining - self._reserved <= 0:
            return False
        self._reserved += 1
        self._settled.clear()
        return True


class ErrorBudget:
    """Unexpected exceptions of one stage (06 A4.11): consecutive and total limits."""

    def __init__(self, consecutive_limit: int, total_limit: int) -> None:
        self._consecutive_limit = consecutive_limit
        self._total_limit = total_limit
        self.consecutive = 0
        self.total = 0

    def record_ok(self) -> None:
        """A unit of work succeeded: the consecutive count starts again."""
        self.consecutive = 0

    def record_error(self) -> bool:
        """Count one unexpected exception; ``True`` when the budget is now exceeded."""
        self.consecutive += 1
        self.total += 1
        return self.consecutive >= self._consecutive_limit or self.total >= self._total_limit


@dataclass(slots=True)
class RunContext:
    """Everything one run of one job shares between its stages and workers."""

    job: Job
    spec: JobSpec
    deadline_at: datetime
    stop: StopController
    progress: ProgressTracker
    budget: ResultBudget
    area: GeoArea | None = None
    drift: DriftCounter | None = None
    errors: ErrorBudget | None = None
    blocked_streak: int = 0
    inflight: int = 0
    finished_cells: int = 0
    cell_finished: asyncio.Condition = field(default_factory=asyncio.Condition)
    counters: Counter[str] = field(default_factory=Counter)

    def require_area(self) -> GeoArea:
        """The planned area; stages after planning always have it."""
        if self.area is None:
            msg = "the job has no area: planning did not run"
            raise RuntimeError(msg)
        return self.area
