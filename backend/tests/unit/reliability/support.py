"""Test helpers for reliability: a clock whose sleepers wake only when time is moved.

``tests.fakes.FakeClock`` advances time inside ``sleep``, which is fine for sequential code but
cannot model several tasks waiting at once. ``ManualClock`` registers each sleeper and wakes
it when the test advances time, or when ``run_until_done`` jumps to the earliest wake time
because every task is blocked on the clock (auto-advance, 06 C2).
"""

import asyncio
import heapq
import uuid
from datetime import datetime, timedelta

from tests.fakes import DEFAULT_START

SETTLE_ROUNDS = 20
"""Event-loop turns given to runnable tasks before time moves."""


class ManualClock:
    """Deterministic clock for concurrent tests."""

    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._now = start
        self._waiters: list[tuple[datetime, int, asyncio.Future[None]]] = []
        self._seq = 0
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        """Return the current fake time."""
        return self._now

    def elapsed(self) -> float:
        """Seconds since ``DEFAULT_START``."""
        return (self._now - DEFAULT_START).total_seconds()

    async def sleep(self, seconds: float) -> None:
        """Suspend until the clock reaches now + ``seconds``."""
        self.sleeps.append(seconds)
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._seq += 1
        heapq.heappush(self._waiters, (self._now + timedelta(seconds=seconds), self._seq, future))
        await future

    async def settle(self) -> None:
        """Let every runnable task run until it blocks."""
        for _ in range(SETTLE_ROUNDS):
            await asyncio.sleep(0)

    def _live(self) -> None:
        while self._waiters and self._waiters[0][2].done():
            heapq.heappop(self._waiters)

    async def _wake_next(self) -> None:
        at, _, future = heapq.heappop(self._waiters)
        self._now = max(self._now, at)
        future.set_result(None)
        await self.settle()

    async def advance(self, seconds: float) -> None:
        """Move time forward by ``seconds``, waking sleepers in order."""
        target = self._now + timedelta(seconds=seconds)
        await self.settle()
        self._live()
        while self._waiters and self._waiters[0][0] <= target:
            await self._wake_next()
            self._live()
        self._now = target
        await self.settle()

    async def advance_to(self, elapsed_s: float) -> None:
        """Move time to ``elapsed_s`` seconds after ``DEFAULT_START``."""
        await self.advance(elapsed_s - self.elapsed())

    async def run_until_done(self, *tasks: asyncio.Task[object]) -> None:
        """Auto-advance: jump to the earliest wake time whenever every task is blocked."""
        await self.settle()
        while not all(t.done() for t in tasks):
            self._live()
            if not self._waiters:
                msg = "tasks are blocked but nothing sleeps on the clock"
                raise RuntimeError(msg)
            await self._wake_next()


class SequentialIds:
    """Deterministic ``IdFactory``: UUIDs with int values 1, 2, 3, …"""

    def __init__(self) -> None:
        self._next = 0

    def __call__(self) -> uuid.UUID:
        self._next += 1
        return uuid.UUID(int=self._next)
