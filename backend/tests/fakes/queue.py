"""Fake task queue that records tasks or runs them inline."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from leadatlas.domain import JsonValue, QueueError, QueueStats

type TaskHandler = Callable[[Mapping[str, JsonValue]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class QueuedTask:
    """One ``enqueue`` call."""

    task: str
    payload: Mapping[str, JsonValue]
    dedup_key: str | None
    delay_s: float | None = None


class FakeTaskQueue:
    """Records enqueued tasks; with ``handlers`` it also runs each task inline.

    A task whose ``dedup_key`` was already enqueued is dropped and listed in ``deduplicated``.
    In inline mode a task without a handler raises ``QueueError``.
    """

    def __init__(self, handlers: Mapping[str, TaskHandler] | None = None) -> None:
        self._handlers = handlers
        self._seen_keys: set[str] = set()
        self.enqueued: list[QueuedTask] = []
        self.deduplicated: list[QueuedTask] = []

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        """Record the task, skipping duplicates, and run it inline when handlers are set.

        ``delay_s`` is recorded only; inline mode runs the task at once.
        """
        queued = QueuedTask(task=task, payload=dict(payload), dedup_key=dedup_key, delay_s=delay_s)
        if dedup_key is not None:
            if dedup_key in self._seen_keys:
                self.deduplicated.append(queued)
                return
            self._seen_keys.add(dedup_key)
        self.enqueued.append(queued)
        if self._handlers is None:
            return
        handler = self._handlers.get(task)
        if handler is None:
            msg = f"no handler registered for task {task!r}"
            raise QueueError(msg)
        await handler(queued.payload)

    async def stats(self) -> QueueStats:
        """Report every recorded task as ready (inline tasks have already run)."""
        ready: dict[str, int] = {}
        if self._handlers is None:
            for queued in self.enqueued:
                ready[queued.task] = ready.get(queued.task, 0) + 1
        return QueueStats(ready=ready)
