"""Port implementations that fail, wait or yield on demand, for the failure-path tests.

Each one delegates to a real in-memory implementation and deviates in a single way, so a test
can put a fault or a real suspension exactly where an ``await`` has to matter. In-memory
repositories never suspend; these do, as a database round trip would.
"""

import asyncio
from collections.abc import Sequence
from typing import Any

from leadatlas.domain import (
    BusinessId,
    JobId,
    JobStage,
    LeadScore,
    PhoneNumber,
    Place,
    Progress,
    ScoreProfile,
    StorageError,
    UpsertResult,
    WebsiteKind,
)
from tests.integration.pipeline.simclock import SimClock

ARRIVAL_ROUNDS = 50
"""Simulated seconds a test gives a worker to reach a gated upsert."""


class FailingBusinesses:
    """Delegates to a business repository but raises for chosen place ids."""

    def __init__(self, inner: Any, bad: set[str]) -> None:
        self._inner = inner
        self._bad = bad

    async def upsert(
        self, place: Place, phone: PhoneNumber | None, kind: WebsiteKind, **kw: Any
    ) -> UpsertResult:
        if place.ids.place_id in self._bad:
            msg = "bad record"
            raise ValueError(msg)
        result: UpsertResult = await self._inner.upsert(place, phone, kind, **kw)
        return result

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class FailingFinish:
    """Delegates to a job repository; ``finish_cell`` raises on the third call."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls = 0

    async def finish_cell(self, *args: Any, **kw: Any) -> None:
        self.calls += 1
        if self.calls == 3:
            msg = "database error (sqlstate 08006)"
            raise StorageError(msg)
        await self._inner.finish_cell(*args, **kw)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class FailingDrift:
    """Delegates to the drift recorder; ``record_job`` raises ``StorageError``."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def record_job(self, job_id: Any, counter: Any) -> None:
        del job_id, counter
        msg = "database error (sqlstate 08006)"
        raise StorageError(msg)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class YieldingProfiles:
    """A profile repository whose ``list`` really suspends, like a database round trip."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def save(self, profile: ScoreProfile) -> None:
        await self._inner.save(profile)

    async def delete(self, name: str) -> None:
        await self._inner.delete(name)

    async def list(self) -> Sequence[ScoreProfile]:
        for _ in range(20):
            await asyncio.sleep(0)
        result: Sequence[ScoreProfile] = await self._inner.list()
        return result


class YieldingBusinesses:
    """A business repository whose upsert suspends several times."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def upsert(
        self, place: Place, phone: PhoneNumber | None, kind: WebsiteKind, **kw: Any
    ) -> UpsertResult:
        for _ in range(5):
            await asyncio.sleep(0)
        result: UpsertResult = await self._inner.upsert(place, phone, kind, **kw)
        return result

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class SlowScores:
    """A score repository whose ``save_many`` takes ``seconds`` on the clock, like a slow query."""

    def __init__(self, inner: Any, clock: SimClock, seconds: float) -> None:
        self._inner = inner
        self._clock = clock
        self._seconds = seconds

    async def save_many(self, items: Sequence[tuple[BusinessId, LeadScore]]) -> None:
        await self._clock.sleep(self._seconds)
        await self._inner.save_many(items)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class CancelOnDone:
    """Delegates to a job repository; the user cancels the job while its ``DONE`` progress is
    written, after the runner has already looked at the cancel flag."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def update_progress(self, job_id: JobId, progress: Progress) -> None:
        await self._inner.update_progress(job_id, progress)
        if progress.stage is JobStage.DONE:
            await self._inner.request_cancel(job_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class GatedBusinesses:
    """Delegates to a business repository.

    ``upsert`` of a held place suspends until the test releases it, as a database round trip
    would, so another collect worker runs meanwhile; ``bad`` places raise once released.
    """

    def __init__(self, inner: Any, *, hold: Sequence[str], bad: frozenset[str]) -> None:
        self._inner = inner
        self._bad = bad
        self.hold = {place_id: asyncio.Event() for place_id in hold}
        self.entered = {place_id: asyncio.Event() for place_id in hold}

    async def upsert(
        self, place: Place, phone: PhoneNumber | None, kind: WebsiteKind, **kw: Any
    ) -> UpsertResult:
        place_id = place.ids.place_id or ""  # a place without an id is never held
        gate = self.hold.get(place_id)
        if gate is not None:
            self.entered[place_id].set()
            await gate.wait()
        if place_id in self._bad:
            msg = "bad record"
            raise ValueError(msg)
        result: UpsertResult = await self._inner.upsert(place, phone, kind, **kw)
        return result

    async def release(self, sim: SimClock, place_id: str) -> None:
        """Let ``place_id``'s upsert return, once a worker is waiting in it."""
        for _ in range(ARRIVAL_ROUNDS):  # bounded: a worker that never arrives fails the test
            if self.entered[place_id].is_set():
                break
            await sim.sleep(1)
        else:
            raise AssertionError(f"no worker reached the upsert of {place_id}")
        self.hold[place_id].set()
        await asyncio.sleep(0)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
