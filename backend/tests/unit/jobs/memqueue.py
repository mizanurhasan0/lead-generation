"""``MemoryQueue``: an in-memory ``QueueBackend`` with the 06 A7.4 semantics, for worker tests.

The PostgreSQL queue is tested against the real table (``tests/integration/pipeline``, marker
``db``); this double lets the worker and maintenance tests run without a database.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from leadatlas.domain import Clock, JsonValue, QueueStats
from leadatlas.jobs.queue import ClaimedTask, DeadLetterHook, backoff_s, stored_error


@dataclass(slots=True)
class Row:
    """One queue row."""

    id: int
    task: str
    payload: Mapping[str, JsonValue]
    dedup_key: str | None
    max_attempts: int
    run_at: datetime
    status: str = "ready"
    attempts: int = 0
    locked_by: str | None = None
    locked_until: datetime | None = None
    last_error: str | None = None
    finished_at: datetime | None = None


class MemoryQueue:
    """In-memory ``QueueBackend`` and ``TaskQueue``."""

    def __init__(
        self, clock: Clock, *, visibility_timeout_s: float = 120.0, max_attempts: int = 3
    ) -> None:
        self._clock = clock
        self._lease = timedelta(seconds=visibility_timeout_s)
        self._max = max_attempts
        self.rows: dict[int, Row] = {}
        self.dead_letter: DeadLetterHook | None = None
        self.heartbeat_ok = True

    def by_task(self, task: str) -> list[Row]:
        """Rows of ``task`` in insertion order."""
        return [r for r in self.rows.values() if r.task == task]

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        """Add a ready row unless one with the key is waiting."""
        if dedup_key is not None and any(
            r.dedup_key == dedup_key and r.status == "ready" for r in self.rows.values()
        ):
            return
        row_id = len(self.rows) + 1
        run_at = self._clock.now() + timedelta(seconds=delay_s or 0.0)
        self.rows[row_id] = Row(row_id, task, dict(payload), dedup_key, self._max, run_at)

    def _runnable(self, row: Row, tasks: Sequence[str], now: datetime) -> bool:
        if row.task not in tasks:
            return False
        if row.status == "running":
            return row.locked_until is not None and row.locked_until < now
        if row.status != "ready" or row.run_at > now:
            return False
        return row.dedup_key is None or not any(
            o.dedup_key == row.dedup_key and o.status == "running" and o.id != row.id
            for o in self.rows.values()
        )

    async def claim(self, tasks: Sequence[str], worker_id: str) -> ClaimedTask | None:
        """Lease the oldest runnable row; rows past their attempts go dead first."""
        while True:
            now = self._clock.now()
            ready = sorted(
                (r for r in self.rows.values() if self._runnable(r, tasks, now)),
                key=lambda r: (r.run_at, r.id),
            )
            if not ready:
                return None
            row = ready[0]
            row.status, row.attempts = "running", row.attempts + 1
            row.locked_by, row.locked_until = worker_id, now + self._lease
            claimed = ClaimedTask(
                row.id, row.task, row.payload, row.attempts, row.dedup_key, row.max_attempts
            )
            if row.attempts <= row.max_attempts:
                return claimed
            row.status = "dead"
            if self.dead_letter is not None:
                await self.dead_letter(claimed)

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        """Extend the lease of ``attempt`` while held by ``worker_id``."""
        row = self.rows[task_id]
        if (
            not self.heartbeat_ok
            or row.status != "running"
            or row.locked_by != worker_id
            or row.attempts != attempt
        ):
            return False
        row.locked_until = self._clock.now() + self._lease
        return True

    def _owned(self, task_id: int, worker_id: str, attempt: int) -> Row | None:
        row = self.rows[task_id]
        held = row.status == "running" and row.locked_by == worker_id
        return row if held and row.attempts == attempt else None

    async def complete(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Mark done (only by the lease holder)."""
        row = self._owned(task_id, worker_id, attempt)
        if row is None:
            return
        row.status, row.finished_at = "done", self._clock.now()

    async def fail(
        self, task_id: int, worker_id: str, error: str, *, attempt: int, retry: bool = True
    ) -> None:
        """Retry with backoff or mark dead (only by the lease holder)."""
        row = self._owned(task_id, worker_id, attempt)
        if row is None:
            return
        row.last_error = stored_error(error)
        if not retry or row.attempts >= row.max_attempts:
            row.status = "dead"
            if self.dead_letter is not None:
                claimed = ClaimedTask(
                    row.id, row.task, row.payload, row.attempts, row.dedup_key, row.max_attempts
                )
                await self.dead_letter(claimed)
            return
        row.status, row.locked_by, row.locked_until = "ready", None, None
        row.run_at = self._clock.now() + timedelta(seconds=backoff_s(row.attempts))

    async def release(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Back to ready with the attempt given back (only by the lease holder)."""
        row = self._owned(task_id, worker_id, attempt)
        if row is None:
            return
        row.status, row.locked_by, row.locked_until = "ready", None, None
        row.attempts, row.run_at = max(row.attempts - 1, 0), self._clock.now()

    async def release_orphans(self, worker_id: str) -> int:
        """Running rows of other workers back to ready."""
        orphans = [
            r for r in self.rows.values() if r.status == "running" and r.locked_by != worker_id
        ]
        for row in orphans:
            row.status, row.locked_by, row.locked_until = "ready", None, None
        return len(orphans)

    async def has_live(self, dedup_key: str) -> bool:
        """Ready, or running with a valid lease."""
        now = self._clock.now()
        return any(
            r.dedup_key == dedup_key
            and (
                r.status == "ready"
                or (r.status == "running" and r.locked_until is not None and r.locked_until >= now)
            )
            for r in self.rows.values()
        )

    async def stats(self) -> QueueStats:
        """Counts per status and task."""
        ready: dict[str, int] = {}
        running: dict[str, int] = {}
        for row in self.rows.values():
            bucket = (
                ready if row.status == "ready" else running if row.status == "running" else None
            )
            if bucket is not None:
                bucket[row.task] = bucket.get(row.task, 0) + 1
        return QueueStats(ready=ready, running=running)

    async def purge_done(self, older_than: datetime) -> int:
        """Delete old done rows."""
        old = [
            i
            for i, r in self.rows.items()
            if r.status == "done" and r.finished_at is not None and r.finished_at < older_than
        ]
        for row_id in old:
            del self.rows[row_id]
        return len(old)
