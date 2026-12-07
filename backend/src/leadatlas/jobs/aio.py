"""Small asyncio helpers built on the injected ``Clock`` (06 A1 ``aio.py``).

Nothing in ``jobs`` calls ``asyncio.sleep`` or ``asyncio.timeout``; time-bounded waits race the
work against ``clock.sleep`` instead, so tests stay deterministic.
"""

import asyncio
from collections.abc import Coroutine, Iterable, Sequence
from typing import Any

from leadatlas.domain import Clock
from leadatlas.reliability.timeout import run_with_timeout


async def race_sleep[T](clock: Clock, work: Coroutine[Any, Any, T], seconds: float) -> T:
    """Run ``work`` for at most ``seconds`` of clock time; ``TimeoutError`` when it is too slow.

    ``work`` is cancelled and awaited on timeout and when the caller is cancelled.
    """
    return await run_with_timeout(clock.sleep(seconds), work)


async def cancel_and_wait(
    tasks: Iterable[asyncio.Task[Any]], clock: Clock, timeout_s: float
) -> tuple[asyncio.Task[Any], ...]:
    """Cancel ``tasks`` and wait up to ``timeout_s`` of clock time for them to end.

    Returns the tasks still running when the time ran out (abandoned, not awaited further).
    Exceptions raised by the cancelled tasks are collected, never re-raised.
    """
    pending = [task for task in tasks if not task.done()]
    for task in pending:
        task.cancel()
    if not pending:
        return ()
    gathered: asyncio.Future[Any] = asyncio.gather(*pending, return_exceptions=True)
    timer: asyncio.Future[Any] = asyncio.ensure_future(clock.sleep(timeout_s))
    try:
        await asyncio.wait([gathered, timer], return_when=asyncio.FIRST_COMPLETED)
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
    return tuple(task for task in pending if not task.done())


async def wait_within[T](
    clock: Clock, futures: Sequence[asyncio.Future[T]], seconds: float
) -> list[asyncio.Future[T]]:
    """Wait up to ``seconds`` of clock time for ``futures``; return those still pending.

    Nothing is cancelled here: the caller decides what an overdue future means. The timer is
    always finished before this returns, also when the caller is cancelled.
    """
    if not futures:
        return []
    everything: asyncio.Future[Any] = asyncio.gather(*futures, return_exceptions=True)
    timer: asyncio.Future[Any] = asyncio.ensure_future(clock.sleep(seconds))
    try:
        await asyncio.wait({everything, timer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        timer.cancel()
        await asyncio.gather(timer, return_exceptions=True)
    return [future for future in futures if not future.done()]


async def wait_event(clock: Clock, event: asyncio.Event, seconds: float) -> bool:
    """Wait until ``event`` is set or ``seconds`` of clock time passed; ``True`` when set."""
    if event.is_set():
        return True
    waiter = asyncio.ensure_future(event.wait())
    timer = asyncio.ensure_future(clock.sleep(seconds))
    try:
        await asyncio.wait({waiter, timer}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (waiter, timer):
            task.cancel()
        await asyncio.gather(waiter, timer, return_exceptions=True)
    return event.is_set()
