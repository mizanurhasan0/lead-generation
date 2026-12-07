"""Builders shared by the canary and health tests."""

import asyncio
from collections.abc import Sequence

from leadatlas.domain import (
    Address,
    CellQuery,
    CollectMode,
    CollectResult,
    DetailEnricher,
    DetailResult,
    GeoPoint,
    Job,
    JobStatus,
    Place,
    PlaceCollector,
    Settings,
)
from leadatlas.reliability import CanaryDeps
from leadatlas.reliability.canary_schedule import CANARY_CELL_ID as CANARY
from tests.fakes import (
    FakeCircuitBreaker,
    FakeDetailEnricher,
    FakeRateLimiter,
    FakeRng,
    InMemoryHealthRepo,
    ScriptedCollector,
)
from tests.fakes.factories import make_collect_result, make_job, make_place
from tests.unit.reliability.support import ManualClock, SequentialIds


def full_place(i: int, **overrides: object) -> Place:
    """A place with every canary-tracked field filled."""
    fields: dict[str, object] = {
        "name": f"Cafe {i}",
        "primary_category": "Cafe",
        "location": GeoPoint(lat=40.758, lng=-73.985),
        "address": Address(full=f"{i} Broadway, New York"),
        "rating": 4.5,
        "review_count": 10,
        "phone_raw": "+1 212 555 0100",
        "website_url": "https://cafe.example",
    }
    return make_place(f"ChIJ{i}", **{**fields, **overrides})


def good_result(n: int = 12, **overrides: object) -> CollectResult:
    return make_collect_result(*(full_place(i) for i in range(n)), **overrides)


class StubJobs:
    def __init__(self, jobs: Sequence[Job] = ()) -> None:
        self.jobs = tuple(jobs)

    async def list_unfinished(self) -> Sequence[Job]:
        return self.jobs


def running_job() -> Job:
    return make_job(status=JobStatus.RUNNING)


class HangingCollector:
    mode = CollectMode.FAST

    def __init__(self) -> None:
        self.cancelled = False

    async def collect(self, query: CellQuery) -> CollectResult:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        raise AssertionError(query)  # pragma: no cover - never reached


class RaisingCollector:
    mode = CollectMode.FAST

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def collect(self, query: CellQuery) -> CollectResult:
        raise self._exc from KeyError(query.keyword)


class RaisingDetail:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        raise self._exc from KeyError((place.name, sorted(needed)))


class Rig:
    """A canary runner wired to fakes and a manual clock."""

    def __init__(
        self,
        result: CollectResult | None = None,
        *,
        settings: Settings | None = None,
        jobs: Sequence[Job] = (),
        detail: DetailEnricher | None = None,
        collector: PlaceCollector | None = None,
    ) -> None:
        self.clock = ManualClock()
        self.health = InMemoryHealthRepo()
        self.breaker = FakeCircuitBreaker()
        self.limiter = FakeRateLimiter()
        self.search: PlaceCollector = collector or ScriptedCollector(
            {CANARY: result or good_result()}
        )
        self.browser = ScriptedCollector(
            {CANARY: result or good_result()}, mode=CollectMode.DETAILED
        )
        self.detail: DetailEnricher = detail or FakeDetailEnricher({"pid:ChIJ0": {"hours": None}})
        self.deps = CanaryDeps(
            clock=self.clock,
            rng=FakeRng.scripted(uniform=[0.05] * 10),
            settings=settings or Settings(),
            health=self.health,
            jobs=StubJobs(jobs),
            breaker=self.breaker,
            limiter=self.limiter,
            collectors={CollectMode.FAST: self.search, CollectMode.DETAILED: self.browser},
            detail=self.detail,
            search_gate=asyncio.Semaphore(1),
            detail_gate=asyncio.Semaphore(3),
            new_id=SequentialIds(),
        )
