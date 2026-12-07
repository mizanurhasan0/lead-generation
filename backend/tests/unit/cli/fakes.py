"""A fake ``CliRuntime`` built from the shared in-memory fakes plus scripted job services."""

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import typer

from leadatlas.cli.main import build_app
from leadatlas.cli.runtime import (
    CheckLevel,
    CliFactories,
    CliRuntime,
    Diagnostics,
    SchemaTools,
)
from leadatlas.domain import (
    CanaryOutcome,
    ConfigError,
    Conflict,
    GeoArea,
    Job,
    JobId,
    JobSpec,
    JobStage,
    JobStatus,
    PhoneNumber,
    Place,
    PlanEstimate,
    StopReason,
    UserId,
    WebsiteKind,
    WebsiteProfile,
)
from leadatlas.domain.settings import Settings
from leadatlas.export import LeadExporter
from tests.fakes import FakeClock, FakeGeocoder, FakeSiteCrawler, InMemoryHealthRepo
from tests.fakes.repos_business import InMemoryBusinessRepo
from tests.fakes.repos_job import InMemoryJobRepo
from tests.fakes.repos_store import MemoryStore
from tests.fakes.repos_website import InMemoryWebsiteRepo
from tests.unit.cli.fakes_ops import FakeCanary, FakeDiagnostics, FakeSchema, ScriptedInterrupts

TERMINAL = {JobStatus.COMPLETED, JobStatus.PARTIAL, JobStatus.FAILED, JobStatus.CANCELLED}


class RecordingJobRepo(InMemoryJobRepo):
    """The in-memory job repository, recording ``get`` calls in the shared call log."""

    def __init__(self, clock: FakeClock, store: MemoryStore, log: list[str]) -> None:
        super().__init__(clock, store)
        self._log = log

    async def get(self, job_id: JobId) -> Job | None:
        self._log.append("jobs.get")
        return await super().get(job_id)


@dataclass(slots=True)
class ScriptedLead:
    """One place the scripted runner "collects", with its optional website profile."""

    place: Place
    phone: PhoneNumber | None = None
    kind: WebsiteKind = WebsiteKind.NONE
    site: WebsiteProfile | None = None
    in_area: bool = True


@dataclass(slots=True)
class Outcome:
    """How a scripted run ends."""

    status: JobStatus = JobStatus.COMPLETED
    stop_reason: StopReason | None = None
    error: str | None = None
    raises: Exception | None = None
    wait_for_cancel: bool = False


class ScriptedJobService:
    """``JobService`` over the in-memory job repository with the 06 lifecycle rules."""

    def __init__(self, jobs: InMemoryJobRepo, log: list[str], estimate: PlanEstimate) -> None:
        self._jobs = jobs
        self._log = log
        self._estimate = estimate
        self.cancels: list[JobId] = []

    async def estimate(self, spec: JobSpec) -> PlanEstimate:
        self._log.append("estimate")
        self.spec = spec
        return self._estimate

    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job:
        self._log.append("create")
        return await self._jobs.create(spec, created_by)

    async def cancel(self, job_id: JobId) -> Job:
        self._log.append("cancel")
        self.cancels.append(job_id)
        job = await self._jobs.get(job_id)
        assert job is not None
        if job.status in TERMINAL:
            raise Conflict("job is finished")
        if job.status is JobStatus.PENDING:
            await self._jobs.transition(
                job_id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.CANCELLED
            )
        else:
            await self._jobs.request_cancel(job_id)
        job = await self._jobs.get(job_id)
        assert job is not None
        return job

    async def resume(self, job_id: JobId) -> Job:
        self._log.append("resume")
        if not await self._jobs.prepare_resume(job_id):
            raise Conflict("job cannot be resumed")
        job = await self._jobs.get(job_id)
        assert job is not None
        return job


class ScriptedRunner:
    """``JobRunner``: collects the scripted leads, writes progress, ends with ``outcome``."""

    def __init__(self, rt: "FakeRuntime", leads: Sequence[ScriptedLead], outcome: Outcome) -> None:
        self._rt = rt
        self._leads = leads
        self._outcome = outcome

    async def run(self, job_id: JobId) -> None:
        rt = self._rt
        rt.log.append("run")
        jobs = rt.jobs
        await jobs.transition(job_id, expected=frozenset({JobStatus.PENDING}), to=JobStatus.RUNNING)
        for item in self._leads:
            domain = None
            if item.site is not None:
                await rt.websites.save(item.site)
                domain = item.site.domain
            result = await rt.businesses.upsert(
                item.place, item.phone, item.kind, website_domain=domain
            )
            await jobs.link_result(
                job_id, result.business_id, distance_m=10.0, in_area=item.in_area
            )
        job = await jobs.get(job_id)
        assert job is not None
        progress = job.progress.model_copy(
            update={"stage": JobStage.ENRICHING, "cells_total": 4, "cells_done": 3,
                    "cells_blocked": 1, "places_found": len(self._leads),
                    "places_new": len(self._leads), "updated_at": rt.clock.now()}
        )  # fmt: skip
        await jobs.update_progress(job_id, progress)
        await rt.clock.sleep(5)
        out = self._outcome
        if out.raises is not None:
            raise out.raises
        if out.wait_for_cancel:
            while not await jobs.is_cancel_requested(job_id):
                await rt.clock.sleep(1)
            await jobs.transition(
                job_id, expected=frozenset({JobStatus.RUNNING}), to=JobStatus.CANCELLED
            )
            return
        await jobs.transition(
            job_id, expected=frozenset({JobStatus.RUNNING}), to=out.status,
            stop_reason=out.stop_reason, error=out.error,
        )  # fmt: skip


@dataclass
class FakeRuntime:
    """Everything a CLI test scripts; ``runtime()`` builds the ``CliRuntime`` view."""

    tmp_path: Path
    settings: Settings
    clock: FakeClock = field(default_factory=FakeClock)
    log: list[str] = field(default_factory=list)
    leads: list[ScriptedLead] = field(default_factory=list)
    outcome: Outcome = field(default_factory=Outcome)
    estimate: PlanEstimate = field(
        default_factory=lambda: PlanEstimate(
            cells=36,
            searches=72,
            est_duration_s_low=720,
            est_duration_s_high=1500,
            warnings=("large area; consider --max-duration above 1h",),
        )
    )
    profiles: dict[str, WebsiteProfile] = field(default_factory=dict)
    canary_outcome: CanaryOutcome | None = CanaryOutcome.PASS
    schema_current: str | None = "0001"
    diag_levels: dict[str, CheckLevel] = field(default_factory=dict)
    interrupt_after: int | None = None
    interactive: bool = False
    worker_seen_s_ago: float | None = None
    settings_error: bool = False
    cities: dict[str, GeoArea] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.store = MemoryStore()
        self.jobs = RecordingJobRepo(self.clock, self.store, self.log)
        self.businesses = InMemoryBusinessRepo(self.clock, self.store)
        self.websites = InMemoryWebsiteRepo(self.clock, self.store)
        self.health = InMemoryHealthRepo()
        self.service = ScriptedJobService(self.jobs, self.log, self.estimate)
        self.crawler = FakeSiteCrawler(self.clock, self.profiles)
        self.canary = FakeCanary(self.clock, self.canary_outcome)
        self.schema = FakeSchema(self.schema_current)
        self.diagnostics = FakeDiagnostics(self.diag_levels)
        self.geocoder = FakeGeocoder(self.cities)
        self.opened_with: list[Settings] = []

    def cli_runtime(self, settings: Settings) -> CliRuntime:
        self.opened_with.append(settings)
        return CliRuntime(
            settings=settings, clock=self.clock, job_service=self.service,
            runner=ScriptedRunner(self, self.leads, self.outcome), jobs=self.jobs,
            businesses=self.businesses,
            exporter=LeadExporter(batch_rows=settings.export_batch_rows,
                                  csv_excel_text=settings.export_csv_excel_text),
            crawler=self.crawler, health=self.health, canary=self.canary, geocoder=self.geocoder,
        )  # fmt: skip

    def factories(self) -> CliFactories:
        def settings() -> Settings:
            if self.settings_error:
                raise ConfigError("invalid settings: database_url")
            return self.settings

        def runtime(s: Settings) -> AbstractAsyncContextManager[CliRuntime]:
            return _ctx(lambda: self.cli_runtime(s))

        def schema(_: Settings) -> AbstractAsyncContextManager[SchemaTools]:
            return _ctx(lambda: self.schema)

        def diagnostics(_: Settings) -> AbstractAsyncContextManager[Diagnostics]:
            return _ctx(lambda: self.diagnostics)

        return CliFactories(
            settings=settings, runtime=runtime, schema=schema, diagnostics=diagnostics,
            interrupts=lambda: ScriptedInterrupts(self.interrupt_after),
            stdin_is_interactive=lambda: self.interactive, stderr_is_tty=lambda: False,
            configure_logging=lambda _: None,
        )  # fmt: skip

    def app(self) -> typer.Typer:
        if self.worker_seen_s_ago is not None:
            seen = self.clock.now() - timedelta(seconds=self.worker_seen_s_ago)
            self.health.heartbeats["w1"] = seen
        return build_app(self.factories())


def _ctx[T](make: Callable[[], T]) -> AbstractAsyncContextManager[T]:
    @asynccontextmanager
    async def cm() -> AsyncIterator[T]:
        yield make()

    return cm()
