"""``Worker``: claim loop, slots, leases, maintenance and graceful shutdown (06 A7.5).

Started as ``python -m leadatlas.jobs.worker``. ``SIGTERM`` / ``SIGINT`` stop claiming, cancel
the handlers (a running job stays ``RUNNING`` and resumable), give them ``shutdown_grace_s`` to
end and hand their tasks back without consuming an attempt. A second signal exits at once.
"""

import asyncio
import os
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

from leadatlas.domain import Clock, Settings
from leadatlas.jobs.aio import wait_event, wait_within
from leadatlas.jobs.finish import error_text
from leadatlas.jobs.lease import LEASE_LOST, Lease, bound_lease, renew_lease
from leadatlas.jobs.maintenance import Maintenance
from leadatlas.jobs.queue import ClaimedTask, QueueBackend
from leadatlas.jobs.tasks import InvalidPayload, Slot, TaskRegistry

MAINTENANCE_INTERVAL_S = 60.0
WORKER_HEARTBEAT_S = 30.0

_log = structlog.get_logger(__name__)


def make_worker_id(start_epoch: int) -> str:
    """``<hostname>:<pid>:<start epoch>``."""
    return f"{socket.gethostname()}:{os.getpid()}:{start_epoch}"


@dataclass(slots=True)
class _Running:
    claimed: ClaimedTask
    slot: Slot
    parent: "asyncio.Task[None] | None" = None
    child: "asyncio.Future[None] | None" = None
    lease: Lease = field(default_factory=Lease)

    @property
    def lease_lost(self) -> bool:
        """Whether a renewal found that another worker holds the task."""
        return self.lease.lost


class Worker:
    """Runs queued tasks in two slot classes: ``job`` (``run_job``) and ``aux`` (the rest)."""

    def __init__(  # noqa: PLR0913, PLR0917 - the worker's collaborators
        self,
        queue: QueueBackend,
        registry: TaskRegistry,
        clock: Clock,
        settings: Settings,
        worker_id: str,
        maintenance: Maintenance | None = None,
    ) -> None:
        self._queue = queue
        self._registry = registry
        self._clock = clock
        self._settings = settings
        self.worker_id = worker_id
        self._maintenance = maintenance
        self._limits: dict[Slot, int] = {
            "job": settings.job_concurrency,
            "aux": settings.aux_task_concurrency,
        }
        self._running: dict[int, _Running] = {}
        self._abandoned: set[asyncio.Future[None]] = set()
        self._stop = asyncio.Event()
        self.stopping = False

    def request_stop(self) -> None:
        """Begin a graceful shutdown (signal handler)."""
        self._stop.set()

    async def run(self) -> None:
        """Recover, then claim and run tasks until ``request_stop``; then shut down."""
        if self._maintenance is not None:
            await self._maintenance.recover_on_start()
            await self._maintenance.touch()
        loops = [asyncio.ensure_future(self._claim_loop())]
        if self._maintenance is not None:
            loops.append(asyncio.ensure_future(self._every(MAINTENANCE_INTERVAL_S, self._tick)))
            loops.append(asyncio.ensure_future(self._every(WORKER_HEARTBEAT_S, self._touch)))
        try:
            await self._stop.wait()
        finally:
            for loop in loops:
                loop.cancel()
            await asyncio.gather(*loops, return_exceptions=True)
            await self.shutdown()

    def busy(self, slot: Slot) -> int:
        """Tasks currently running in ``slot``."""
        return sum(1 for r in self._running.values() if r.slot == slot)

    async def claim_once(self) -> int:
        """Fill every free slot once; return how many tasks were started."""
        started = 0
        for slot, limit in self._limits.items():
            names = self._registry.names(slot)
            while names and self.busy(slot) < limit and not self.stopping:
                try:
                    claimed = await self._queue.claim(names, self.worker_id)
                except Exception:  # boundary: retry on the next poll
                    _log.error("task.claim_failed", exc_info=True)
                    return started
                if claimed is None:
                    break
                self._start(claimed, slot)
                started += 1
        return started

    async def shutdown(self) -> None:
        """Cancel handlers, wait ``shutdown_grace_s``, release their tasks, abandon the rest."""
        self.stopping = True
        running = list(self._running.values())
        for item in running:
            # A handler whose lease was lost is already cancelled; a second cancel would cut
            # its own cleanup short.
            if item.child is not None and not item.lease_lost:
                item.child.cancel()
        awaited = [r.parent for r in running if r.parent is not None]
        stragglers = list(self._abandoned)  # abandoned after a lost lease: they had their grace
        for child in stragglers:
            child.cancel()
        grace = self._settings.shutdown_grace_s
        late = await wait_within(self._clock, [*awaited, *stragglers], grace)
        for future in late:
            _log.error("task.abandoned")
            future.cancel()
        if late:
            await asyncio.gather(*late, return_exceptions=True)
        _log.info("worker.stopped", worker_id=self.worker_id)

    async def _claim_loop(self) -> None:
        while not self.stopping:
            await self.claim_once()
            await wait_event(self._clock, self._stop, self._settings.queue_poll_interval_s)

    async def _every(self, seconds: float, action: Callable[[], Awaitable[None]]) -> None:
        while True:
            await self._clock.sleep(seconds)
            await action()

    async def _tick(self) -> None:
        if self._maintenance is not None:
            await self._maintenance.tick()

    async def _touch(self) -> None:
        if self._maintenance is None:  # pragma: no cover - only scheduled with maintenance
            return
        try:
            await self._maintenance.touch()
        except Exception:  # boundary: the next beat retries
            _log.warning("worker.heartbeat_failed", exc_info=True)

    def _start(self, claimed: ClaimedTask, slot: Slot) -> None:
        item = _Running(claimed, slot)
        self._running[claimed.id] = item
        with bound_lease(item.lease):  # the handler and its tasks see this task's lease
            item.parent = asyncio.ensure_future(self._execute(item))
        _log.info("task.claimed", task_id=claimed.id, task=claimed.task, attempt=claimed.attempt)

    async def _execute(self, item: _Running) -> None:
        claimed = item.claimed
        try:
            with structlog.contextvars.bound_contextvars(
                task_id=claimed.id, attempt=claimed.attempt
            ):
                await self._supervise(item)
        finally:
            self._running.pop(claimed.id, None)  # frees the slot

    async def _supervise(self, item: _Running) -> None:
        claimed = item.claimed
        if self.stopping:  # claimed just before shutdown: hand the task back unrun
            await self._call(
                self._queue.release(claimed.id, self.worker_id, attempt=claimed.attempt),
                "release",
            )
            return
        registered = self._registry.get(claimed.task)
        if registered is None:
            await self._settle(claimed, "unknown task", retry=False)
            return
        child = asyncio.ensure_future(registered.handler(claimed.payload, claimed))
        item.child = child
        beat = asyncio.ensure_future(
            renew_lease(
                self._queue,
                self._clock,
                self._settings,
                self.worker_id,
                task_id=claimed.id,
                attempt=claimed.attempt,
                lease=item.lease,
            )
        )
        try:
            await self._wait(child, item)
        except asyncio.CancelledError:
            child.cancel()  # the parent was cancelled (shutdown): the handler goes with it
            raise
        finally:
            beat.cancel()
            await asyncio.gather(beat, return_exceptions=True)
        if not child.done():  # abandoned after its lease was lost: the new owner has the task
            return
        if child.cancelled():
            if not item.lease_lost:
                await self._call(
                    self._queue.release(claimed.id, self.worker_id, attempt=claimed.attempt),
                    "release",
                )
                _log.info("task.released", task=claimed.task)
            return
        exc = child.exception()
        if exc is None:
            await self._call(
                self._queue.complete(claimed.id, self.worker_id, attempt=claimed.attempt),
                "complete",
            )
            _log.info("task.finished", task=claimed.task)
        else:
            _log.error("task.failed", task=claimed.task, exc_info=exc)
            await self._settle(claimed, error_text(exc), retry=not isinstance(exc, InvalidPayload))

    async def _wait(self, child: asyncio.Future[None], item: _Running) -> None:
        """Wait for the handler to end; once the lease is lost, cancel it and bound the wait.

        The cancelled handler gets ``shutdown_grace_s`` to end, as at shutdown. One that will
        not end (a cleanup that hangs) is then abandoned and its slot given back: it must not
        block the worker for good while the heartbeat still reports the worker alive.
        """
        lost: asyncio.Future[Any] = asyncio.ensure_future(item.lease.taken.wait())
        try:
            await asyncio.wait([child, lost], return_when=asyncio.FIRST_COMPLETED)
        finally:
            lost.cancel()
            await asyncio.gather(lost, return_exceptions=True)
        if child.done():
            return
        child.cancel(LEASE_LOST)
        if await wait_within(self._clock, [child], self._settings.shutdown_grace_s):
            _log.error("task.abandoned", task=item.claimed.task, task_id=item.claimed.id)
            self._abandoned.add(child)

    async def _settle(self, claimed: ClaimedTask, error: str, *, retry: bool) -> None:
        await self._call(
            self._queue.fail(
                claimed.id, self.worker_id, error, attempt=claimed.attempt, retry=retry
            ),
            "fail",
        )

    async def _call(self, op: Awaitable[None], name: str) -> None:
        try:
            await op
        except Exception:  # boundary: the lease expires and the task is redelivered
            _log.error("task.queue_call_failed", op=name, exc_info=True)


def main() -> None:
    """Entry point of ``python -m leadatlas.jobs.worker``.

    The process exits with the status ``serve`` returns (``jobs/process.py``).
    """
    from leadatlas.jobs.process import serve  # noqa: PLC0415 - it imports this module back

    raise SystemExit(asyncio.run(serve(Settings())))


if __name__ == "__main__":
    main()
