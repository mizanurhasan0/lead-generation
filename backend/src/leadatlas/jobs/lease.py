"""The queue lease of the task a handler runs in (06 A7.4): its state, its renewal, its loss.

The worker binds a ``Lease`` in the context of every handler it starts, and the handler's own
tasks inherit it. When a renewal shows that another worker holds the task, ``renew_lease``
marks the lease lost and the worker cancels the handler. The job runner reads the flag, not
the cancellation's message: a second cancellation (a shutdown arriving during unwinding) would
replace that message, but it cannot replace the flag.
"""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import structlog

from leadatlas.domain import Clock, Settings
from leadatlas.jobs.queue import QueueBackend

LEASE_LOST = "lease_lost"
"""Message of the cancellation a handler receives once its lease was lost."""

_log = structlog.get_logger(__name__)


@dataclass(slots=True)
class Lease:
    """Lease state of one running task, shared by its renewal, the worker and its handler."""

    lost: bool = False
    taken: asyncio.Event = field(default_factory=asyncio.Event)
    """Set once the lease was lost: whoever waits on the handler learns it at once."""

    def lose(self) -> None:
        """Mark the lease lost: another worker holds the task now."""
        self.lost = True
        self.taken.set()


_running: ContextVar[Lease | None] = ContextVar("leadatlas_task_lease", default=None)
"""Task-local: the lease of the handler the caller runs in, ``None`` outside one."""


def lease_lost() -> bool:
    """Whether the lease of the running task was lost, so another worker owns it now."""
    lease = _running.get()
    return lease is not None and lease.lost


@contextmanager
def bound_lease(lease: Lease) -> Iterator[None]:
    """Make ``lease`` the lease of every task started inside the block."""
    token = _running.set(lease)
    try:
        yield
    finally:
        _running.reset(token)


CADENCE_FRACTION = 4
"""Renewals happen at least four times per lease, whatever ``queue_heartbeat_interval_s`` says."""
MIN_RETRY_S = 1.0
"""Shortest pause between a failed renewal and the next attempt."""
CALL_TIMEOUT_FRACTION = 4
"""A renewal call gets at most this fraction of the loss limit. With the cadence above, one
hung call then leaves time for another renewal before the limit."""


@dataclass(slots=True)
class _Renewal:
    """Shared state of the renewal loop and the watchdog."""

    last_success: datetime
    calls: set[asyncio.Future[bool]] = field(default_factory=set)


def _abandon(call: asyncio.Future[bool], calls: set[asyncio.Future[bool]]) -> None:
    """Cancel a renewal call without waiting for it: its cleanup may hang (dead connection)."""
    call.cancel()
    calls.add(call)

    def done(future: asyncio.Future[bool]) -> None:
        calls.discard(future)
        if not future.cancelled():
            future.exception()  # retrieved: a late failure of an abandoned call is expected

    call.add_done_callback(done)


async def _watchdog(clock: Clock, state: _Renewal, limit_s: float) -> None:
    """Return once ``limit_s`` passed since the last successful renewal; waits for no call."""
    while True:
        due = state.last_success + timedelta(seconds=limit_s)
        wait = (due - clock.now()).total_seconds()
        if wait <= 0:
            return
        await clock.sleep(wait)


async def _renew(  # noqa: PLR0913, PLR0917 - what one renewal loop needs
    queue: QueueBackend,
    clock: Clock,
    worker_id: str,
    task_id: int,
    attempt: int,
    state: _Renewal,
    timing: tuple[float, float, float],
) -> None:
    """Renew until a renewal answers ``False`` (another worker holds the task); then return."""
    interval_s, limit_s, call_timeout_s = timing
    while True:
        remaining = (state.last_success - clock.now()).total_seconds() + limit_s
        await clock.sleep(min(interval_s, max(remaining / 2, MIN_RETRY_S)))
        started = clock.now()  # the lease is extended from about this moment on
        call = asyncio.ensure_future(queue.heartbeat(task_id, worker_id, attempt=attempt))
        timer = asyncio.ensure_future(clock.sleep(call_timeout_s))
        try:
            await asyncio.wait([call, timer], return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)
            if not call.done():
                _abandon(call, state.calls)
        if not call.done() or call.cancelled():
            _log.warning("task.heartbeat_timeout")
            continue
        if call.exception() is not None:
            _log.warning("task.heartbeat_failed", exc_info=call.exception())
            continue
        if call.result():
            state.last_success = max(state.last_success, started)
            continue
        _log.error("task.lease_lost", answer=False)
        return


async def renew_lease(  # noqa: PLR0913 - what one renewal needs
    queue: QueueBackend,
    clock: Clock,
    settings: Settings,
    worker_id: str,
    *,
    task_id: int,
    attempt: int,
    lease: Lease,
) -> None:
    """Renew the lease of ``attempt`` of ``task_id`` until it may no longer be ours.

    Then ``lease.lose()``.

    Loss is declared by whichever comes first: a renewal answering ``False``, or an independent
    watchdog at the last successful renewal's start plus half the visibility timeout. The
    watchdog waits for no call, and a renewal that times out is abandoned (cancelled, never
    awaited), so the handler is cancelled at least half a lease before ``locked_until``. The
    renewal cadence is clamped to a quarter of the lease and shortens as the deadline nears.
    """
    lease_s = settings.queue_visibility_timeout_s
    limit_s = lease_s / 2
    interval_s = min(settings.queue_heartbeat_interval_s, lease_s / CADENCE_FRACTION)
    call_timeout_s = min(interval_s, limit_s / CALL_TIMEOUT_FRACTION)
    state = _Renewal(last_success=clock.now())
    renew = asyncio.ensure_future(
        _renew(
            queue, clock, worker_id, task_id, attempt, state, (interval_s, limit_s, call_timeout_s)
        )
    )
    watch = asyncio.ensure_future(_watchdog(clock, state, limit_s))
    try:
        await asyncio.wait([renew, watch], return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (renew, watch):
            task.cancel()
        await asyncio.gather(renew, watch, return_exceptions=True)
        for call in list(state.calls):
            call.cancel()  # abandoned calls are never awaited
    if watch.done() and not watch.cancelled():
        _log.error("task.lease_lost", answer=None, since_success_s=limit_s)
    lease.lose()
