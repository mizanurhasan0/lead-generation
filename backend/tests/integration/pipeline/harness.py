"""``make_deps`` and ``Harness``: a fully faked pipeline over in-memory repositories (06 A9)."""

import dataclasses
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from leadatlas.domain import (
    Cell,
    CellStatus,
    CircuitBreaker,
    Clock,
    CollectMode,
    Job,
    JobId,
    JobSpec,
    JobStatus,
    Settings,
    StopReason,
)
from leadatlas.jobs import Deps, Gates, JobRunner, JobService
from leadatlas.reliability import (
    BreakerPolicy,
    DriftRecorder,
    PersistentCircuitBreaker,
    TripWire,
)
from leadatlas.storage.repositories import Repositories
from tests.fakes import (
    FakeBrowsers,
    FakeCircuitBreaker,
    FakeDetailEnricher,
    FakeDomainVerifier,
    FakeGeocoder,
    FakeMailCheckApplier,
    FakeRateLimiter,
    FakeRng,
    FakeSiteCrawler,
    FakeTaskQueue,
    FakeWebsiteClassifier,
    InMemoryJobSignals,
)
from tests.fakes.factories import make_job_spec
from tests.fakes.repos import (
    InMemoryHealthRepo,
    InMemoryJobRepo,
    MemoryStore,
    in_memory_repositories,
)
from tests.integration.pipeline.fakes import (
    FakePhones,
    FakePlanner,
    FakeScorer,
    ScriptCollector,
    distance_m,
    in_area,
)

_ids = iter(range(1, 1_000_000))


def make_settings(**overrides: object) -> Settings:
    """Settings with test defaults (no environment surprises for the values used here)."""
    return Settings.model_validate(overrides)


def spec(**overrides: object) -> JobSpec:
    """A one-keyword FAST job over the Dhaka test box without enrichment by default."""
    fields: dict[str, object] = {"collect_mode": CollectMode.FAST, "enrich_mode": "off"}
    fields.update(overrides)
    return make_job_spec(**fields)


def real_breaker(clock: Clock, repos: Repositories, settings: Settings) -> CircuitBreaker:
    """The production breaker over the in-memory health repository."""
    return PersistentCircuitBreaker(repos.health, clock, BreakerPolicy.from_settings(settings))


def make_deps(
    clock: Clock,
    *,
    settings: Settings | None = None,
    repos: Repositories | None = None,
    collector: ScriptCollector | None = None,
    **overrides: Any,
) -> Deps:
    """A fully faked ``Deps``; ``overrides`` replace single fields."""
    settings = settings or make_settings()
    repos = repos or in_memory_repositories(clock, MemoryStore())
    collector = collector or ScriptCollector(clock)
    collectors = dict.fromkeys(CollectMode, collector)
    deps = Deps(
        clock=clock,
        rng=FakeRng(seed=1),
        settings=settings,
        jobs=repos.jobs,
        businesses=repos.businesses,
        websites=repos.websites,
        scores=repos.scores,
        score_profiles=repos.score_profiles,
        health=repos.health,
        geocoder=FakeGeocoder(),
        planner=FakePlanner(),
        distance_from_center_m=distance_m,
        is_in_area=in_area,
        collectors=collectors,
        detail=FakeDetailEnricher(),
        crawler=FakeSiteCrawler(clock),
        verifier=FakeDomainVerifier(),
        mail_checks=FakeMailCheckApplier(),
        phones=FakePhones(),
        classifier=FakeWebsiteClassifier(),
        scorer=FakeScorer(),
        limiter=FakeRateLimiter(),
        breaker=FakeCircuitBreaker(),
        signals=InMemoryJobSignals(),
        browsers=(FakeBrowsers(),),
        drift=DriftRecorder(repos.health, clock, TripWire.from_settings(settings), _new_id),
        gates=Gates.from_settings(settings),
    )
    return dataclasses.replace(deps, **overrides)


def _new_id() -> uuid.UUID:
    """Deterministic ids for drift rows."""
    return uuid.UUID(int=next(_ids))


@dataclass(slots=True)
class Harness:
    """One faked pipeline: deps, repositories, the collector and a service over a fake queue."""

    clock: Clock
    deps: Deps
    repos: Repositories
    store: MemoryStore
    collector: ScriptCollector
    planner: FakePlanner
    signals: InMemoryJobSignals
    queue: FakeTaskQueue

    @classmethod
    def build(
        cls,
        clock: Clock,
        *,
        settings: Settings | None = None,
        collector: ScriptCollector | None = None,
        repos: Repositories | None = None,
        **overrides: Any,
    ) -> "Harness":
        """Build a harness; ``overrides`` go to ``make_deps``."""
        if repos is None:
            store = MemoryStore()
            repos = in_memory_repositories(clock, store)
        elif isinstance(repos.jobs, InMemoryJobRepo):
            store = repos.jobs.store
        else:
            store = MemoryStore()  # SQL repositories: the store stays empty and unused
        collector = collector or ScriptCollector(clock)
        planner = overrides.pop("planner", None) or FakePlanner()
        signals = overrides.pop("signals", None) or InMemoryJobSignals()
        deps = make_deps(
            clock,
            settings=settings,
            repos=repos,
            collector=collector,
            planner=planner,
            signals=signals,
            **overrides,
        )
        return cls(clock, deps, repos, store, collector, planner, signals, FakeTaskQueue())

    async def initial_cells(self) -> list[Cell]:
        """The planner's initial cells of the default job spec."""
        area = await self.deps.geocoder.resolve(spec().location)
        return list(self.planner.initial_cells(area, spec().grid))

    @property
    def service(self) -> JobService:
        """A ``JobService`` over the harness's repositories and fake queue."""
        d = self.deps
        return JobService(d.jobs, self.queue, d.signals, d.geocoder, d.planner)

    @property
    def runner(self) -> JobRunner:
        """A fresh ``JobRunner`` over the harness's deps."""
        return JobRunner(self.deps)

    async def create(self, job_spec: JobSpec | None = None) -> Job:
        """Create a ``PENDING`` job."""
        return await self.service.create(job_spec or spec())

    async def run(self, job_spec: JobSpec | None = None) -> Job:
        """Create and run one job to its end; return the stored job."""
        job = await self.create(job_spec)
        await self.runner.run(job.id)
        return await self.job(job.id)

    async def job(self, job_id: JobId) -> Job:
        """The stored job."""
        job = await self.deps.jobs.get(job_id)
        assert job is not None
        return job

    def force_status(self, job_id: JobId, status: JobStatus) -> None:
        """Set a stored job's status directly, with consistent ``stop_reason`` and ``error``."""
        state = self.store.jobs[job_id]
        state.status = status
        partial = status in {JobStatus.PARTIAL, JobStatus.CANCELLED}
        state.stop_reason = StopReason.BLOCKED if partial else None
        state.error = "forced" if status is JobStatus.FAILED else None

    async def statuses(self, job_id: JobId) -> dict[str, CellStatus]:
        """Cell id to status."""
        return {str(r.cell.id): r.status for r in await self.deps.jobs.list_cells(job_id)}

    async def count(self, job_id: JobId, status: CellStatus) -> int:
        """How many cells have ``status``."""
        return sum(1 for s in (await self.statuses(job_id)).values() if s is status)

    @property
    def crawler(self) -> FakeSiteCrawler:
        """The fake site crawler."""
        assert isinstance(self.deps.crawler, FakeSiteCrawler)
        return self.deps.crawler

    @property
    def detail(self) -> FakeDetailEnricher:
        """The fake detail enricher."""
        assert isinstance(self.deps.detail, FakeDetailEnricher)
        return self.deps.detail

    @property
    def verifier(self) -> FakeDomainVerifier:
        """The fake domain verifier."""
        assert isinstance(self.deps.verifier, FakeDomainVerifier)
        return self.deps.verifier

    @property
    def health(self) -> InMemoryHealthRepo:
        """The in-memory health repository."""
        assert isinstance(self.repos.health, InMemoryHealthRepo)
        return self.repos.health

    def browsers(self) -> Sequence[FakeBrowsers]:
        """The fake browser owners."""
        return [b for b in self.deps.browsers if isinstance(b, FakeBrowsers)]
