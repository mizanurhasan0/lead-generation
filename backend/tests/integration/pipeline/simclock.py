"""``SimClock``: a fake clock that advances by itself when every task waits on it (06 C2).

``sleep`` registers a waiter and suspends. A driver task lets the event loop settle; when no
other callback is ready (every task is blocked, on the clock or on something only the clock can
release), it jumps to the earliest wake time and wakes that waiter. Concurrent timing is
therefore deterministic and no test waits in real time. The shared ``tests.fakes.FakeClock``
advances instantly on each ``sleep``, which breaks watchers that sleep until a deadline.
"""

import asyncio
import heapq
from datetime import UTC, datetime, timedelta

from tests.fakes import DEFAULT_START

SETTLE_ROUNDS = 3
"""Consecutive idle loop iterations required before the clock jumps."""


class SimClock:
    """Deterministic auto-advancing clock implementing the ``Clock`` port."""

    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._now = start.astimezone(UTC)
        self._heap: list[tuple[datetime, int, asyncio.Future[None]]] = []
        self._seq = 0
        self._driver: asyncio.Task[None] | None = None
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        """The current simulated time."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move time forward by hand (for tests that drive time explicitly)."""
        self._now += timedelta(seconds=seconds)

    def elapsed(self, since: datetime = DEFAULT_START) -> float:
        """Seconds of simulated time since ``since``."""
        return (self._now - since).total_seconds()

    async def sleep(self, seconds: float) -> None:
        """Suspend until the simulated time reaches ``now + seconds``."""
        self.sleeps.append(seconds)
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        wake = self._now + timedelta(seconds=seconds)
        heapq.heappush(self._heap, (wake, self._seq, future))
        self._seq += 1
        if self._driver is None or self._driver.done():
            self._driver = asyncio.get_running_loop().create_task(self._drive())
        await future

    async def aclose(self) -> None:
        """Stop the driver (called by the fixture after each test)."""
        driver, self._driver = self._driver, None
        if driver is not None and not driver.done():
            driver.cancel()
            await asyncio.gather(driver, return_exceptions=True)

    async def _settle(self) -> None:
        loop = asyncio.get_running_loop()
        idle = 0
        while idle < SETTLE_ROUNDS:
            await asyncio.sleep(0)
            ready = getattr(loop, "_ready", None)
            idle = idle + 1 if not ready else 0

    async def _drive(self) -> None:
        while True:
            await self._settle()
            while self._heap and self._heap[0][2].done():
                heapq.heappop(self._heap)
            if not self._heap:
                return
            wake, _, future = heapq.heappop(self._heap)
            self._now = max(self._now, wake)
            future.set_result(None)


class IoClock:
    """A clock for tests with real I/O (PostgreSQL), where ``SimClock`` cannot tell an idle
    loop from one waiting on a socket.

    Sleeps up to ``instant_s`` advance time at once; longer sleeps (deadline and cancel
    watchers) never return on their own and end only by cancellation.
    """

    def __init__(self, start: datetime = DEFAULT_START, *, instant_s: float = 5.0) -> None:
        self._now = start.astimezone(UTC)
        self._instant_s = instant_s

    def now(self) -> datetime:
        """The current time."""
        return self._now

    async def sleep(self, seconds: float) -> None:
        """Advance at once for short waits; block until cancelled for long ones."""
        if seconds > self._instant_s:
            await asyncio.get_running_loop().create_future()
        self._now += timedelta(seconds=max(seconds, 0.0))
        await asyncio.sleep(0)
