"""``ProgressTracker``: in-memory counters with a throttled flush (06 A4.9).

At most one ``update_progress`` per job per ``progress_min_interval_s``. A change flushes at
once when the last write is old enough, otherwise one trailing write is scheduled at the end of
the interval. A forced flush (stage change, finish, shutdown) waits out the interval and always
writes.
"""

import asyncio
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import (
    CellStatus,
    Clock,
    JobCounts,
    JobId,
    JobRepo,
    JobSignals,
    JobStage,
    JobStatus,
    Progress,
)
from leadatlas.jobs.events import progress_signal, publish_safely

COUNTERS = (
    "cells_total",
    "cells_done",
    "cells_blocked",
    "cells_truncated",
    "places_found",
    "places_new",
    "details_total",
    "details_done",
    "websites_total",
    "websites_done",
)

_log = structlog.get_logger(__name__)


class ProgressTracker:
    """Owns the mutable ``Progress`` counters of one run and writes them to the job row."""

    def __init__(  # noqa: PLR0913, PLR0917 - collaborators of one tracker
        self,
        job_id: JobId,
        jobs: JobRepo,
        signals: JobSignals,
        clock: Clock,
        min_interval_s: float,
        initial: Progress,
    ) -> None:
        self._job_id = job_id
        self._jobs = jobs
        self._signals = signals
        self._clock = clock
        self._interval = timedelta(seconds=min_interval_s)
        self.stage = initial.stage
        self.values: dict[str, int] = {name: getattr(initial, name) for name in COUNTERS}
        self._last_write: datetime | None = None
        self._trailing: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.writes = 0

    def snapshot(self) -> Progress:
        """The current counters as a ``Progress`` stamped now."""
        return Progress(stage=self.stage, updated_at=self._clock.now(), **self.values)

    def add(self, name: str, count: int = 1) -> None:
        """Increase one counter and schedule a write."""
        self.values[name] += count
        self.changed()

    def set(self, **values: int) -> None:
        """Set counters and schedule a write when one of them changed."""
        if any(self.values[name] != value for name, value in values.items()):
            self.values.update(values)
            self.changed()

    def sync_counts(self, counts: JobCounts) -> None:
        """Rebuild the cell and place counters from rows (never from the stored progress)."""
        self.set(
            cells_total=sum(counts.cells.values()),
            cells_done=counts.cell_count(CellStatus.DONE) + counts.cell_count(CellStatus.SPLIT),
            cells_blocked=counts.cell_count(CellStatus.BLOCKED),
            cells_truncated=counts.cells_truncated,
            places_found=counts.results_total,
            places_new=counts.results_new,
        )

    def changed(self) -> None:
        """Mark the counters dirty: write now, or schedule one trailing write."""
        if self._trailing is not None and not self._trailing.done():
            return
        delay = self._remaining_s()
        self._trailing = asyncio.ensure_future(self._write_after(delay))

    async def flush(self, stage: JobStage | None = None) -> None:
        """Forced write (optionally entering ``stage``): waits out the interval, never skipped."""
        if stage is not None:
            self.stage = stage
        trailing = self._trailing
        if trailing is not None and not trailing.done():
            trailing.cancel()
            await asyncio.gather(trailing, return_exceptions=True)
        async with self._lock:
            delay = self._remaining_s()
            if delay > 0:
                await self._clock.sleep(delay)
            await self._write()

    async def aclose(self) -> None:
        """Cancel a scheduled trailing write (used after the final forced flush)."""
        trailing, self._trailing = self._trailing, None
        if trailing is not None and not trailing.done():
            trailing.cancel()
            await asyncio.gather(trailing, return_exceptions=True)

    def _remaining_s(self) -> float:
        if self._last_write is None:
            return 0.0
        due = self._last_write + self._interval
        return max((due - self._clock.now()).total_seconds(), 0.0)

    async def _write_after(self, delay: float) -> None:
        if delay > 0:
            await self._clock.sleep(delay)
        async with self._lock:
            remaining = self._remaining_s()
            if remaining > 0:  # a forced flush wrote while this write was waiting
                await self._clock.sleep(remaining)
            try:
                await self._write()
            except Exception:  # boundary: a failed background write is retried by the next one
                _log.warning("progress.write_failed", exc_info=True)

    async def _write(self) -> None:
        progress = self.snapshot()
        self._last_write = progress.updated_at
        await self._jobs.update_progress(self._job_id, progress)
        self.writes += 1
        await publish_safely(
            self._signals, progress_signal(self._job_id, JobStatus.RUNNING, progress)
        )
