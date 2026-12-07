"""The worker-side queue protocol and its pure rules (06 A7.2, A7.4).

``TaskQueue`` (domain) is what ``api``, ``cli`` and services see; the worker uses the wider
``QueueBackend``. ``PgTaskQueue`` (``queue_pg.py``) implements both.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from leadatlas.domain import JsonValue, QueueStats
from leadatlas.jobs.finish import redact

BACKOFF_BASE_S = 30.0
BACKOFF_MAX_S = 600.0
LAST_ERROR_MAX_CHARS = 500
DEAD_RETENTION_S = 30 * 86_400
"""``dead`` rows are kept for 30 days (06 A7.4)."""
DEFAULT_MAX_ATTEMPTS = 3
"""Attempts of a task whose name has no registration of its own."""


@dataclass(frozen=True, slots=True)
class ClaimedTask:
    """One task leased by a worker; ``attempt`` counts this delivery (1 = first)."""

    id: int
    task: str
    payload: Mapping[str, JsonValue]
    attempt: int
    dedup_key: str | None
    max_attempts: int = 1


type DeadLetterHook = Callable[[ClaimedTask], Awaitable[None]]
"""Runs when a task is marked ``dead`` (attempts exhausted)."""


class QueueBackend(Protocol):
    """What the worker needs from the queue (06 A7.2)."""

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        """Add a task; a waiting task with the same ``dedup_key`` makes this a no-op."""

    async def claim(self, tasks: Sequence[str], worker_id: str) -> ClaimedTask | None:
        """Lease the oldest runnable task of ``tasks``, or ``None``."""

    async def heartbeat(self, task_id: int, worker_id: str, *, attempt: int) -> bool:
        """Extend the lease of ``attempt``; ``False`` means that lease was lost."""

    async def complete(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Mark the task ``done``; a no-op unless ``worker_id`` still holds the lease of
        ``attempt``."""

    async def fail(
        self, task_id: int, worker_id: str, error: str, *, attempt: int, retry: bool = True
    ) -> None:
        """Retry with backoff, or mark ``dead`` (attempts exhausted or ``retry=False``);
        a no-op unless ``worker_id`` still holds the lease of ``attempt``."""

    async def release(self, task_id: int, worker_id: str, *, attempt: int) -> None:
        """Hand the task back at once without consuming an attempt (shutdown); a no-op
        unless ``worker_id`` still holds the lease of ``attempt``."""

    async def release_orphans(self, worker_id: str) -> int:
        """Return every running task not leased by ``worker_id`` to ``ready``."""

    async def has_live(self, dedup_key: str) -> bool:
        """A task with this key is ready, or running with a valid lease."""

    async def stats(self) -> QueueStats:
        """Queue depth for health."""

    async def purge_done(self, older_than: datetime) -> int:
        """Delete ``done`` rows finished before ``older_than`` (and old ``dead`` rows)."""


def backoff_s(attempts: int) -> float:
    """Delay before retry number ``attempts``: ``min(600, 30 * 2^(attempts - 1))``."""
    exponent = max(attempts - 1, 0)
    return min(BACKOFF_MAX_S, BACKOFF_BASE_S * 2.0**exponent)


def stored_error(error: str) -> str:
    """``last_error`` as stored: redacted and at most 500 characters."""
    return redact(error)[:LAST_ERROR_MAX_CHARS]
