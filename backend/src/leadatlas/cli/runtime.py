"""What the CLI needs from the composition root, and how commands obtain it (07 §16).

The CLI holds no pipeline: every collaborator arrives through ``CliFactories``. The default
factories (``cli.wiring``) open the 06 container built with ``role="cli"``; tests replace them
with fakes. The ``*Port`` protocols are the CLI's view of the ``jobs`` and ``reliability``
facades; they mirror 06 A1 / A9 so the real classes satisfy them structurally.

``SchemaNotCurrentError``, ``CheckLevel`` and ``CheckResult`` are declared in ``leadatlas.domain``
and re-exported here: the composition root raises and builds the very same objects, and it may
not import ``cli`` (D1, D8).
"""

import asyncio
from collections.abc import Callable, Coroutine
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from leadatlas.domain import (
    BusinessRepo,
    CanaryMode,
    CanaryRun,
    CheckLevel,
    CheckResult,
    Clock,
    ConfigError,
    Exporter,
    Geocoder,
    HealthRepo,
    Job,
    JobId,
    JobRepo,
    JobSpec,
    LocationSpec,
    PlanEstimate,
    SchemaNotCurrentError,
    SiteCrawler,
    UserId,
)
from leadatlas.domain.settings import Settings

__all__ = [
    "CanaryPort",
    "CheckLevel",
    "CheckResult",
    "CliFactories",
    "CliRuntime",
    "Diagnostics",
    "Interrupts",
    "JobRunnerPort",
    "JobServicePort",
    "SchemaNotCurrentError",
    "SchemaTools",
    "run_async",
]


class JobServicePort(Protocol):
    """``jobs.JobService`` (06 A1): the only entry point for job lifecycle changes."""

    async def estimate(self, spec: JobSpec) -> PlanEstimate:
        """Plan the job without persisting anything."""
        ...

    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job:
        """Persist a ``PENDING`` job and enqueue ``run_job``."""
        ...

    async def cancel(self, job_id: JobId) -> Job:
        """Cancel a pending job or request a cooperative cancel; ``Conflict`` when terminal."""
        ...

    async def resume(self, job_id: JobId) -> Job:
        """``prepare_resume`` and enqueue; ``Conflict`` unless partial, cancelled or failed."""
        ...


class JobRunnerPort(Protocol):
    """``jobs.JobRunner`` (06 A4.2): the orchestrator the worker's ``run_job`` handler calls."""

    async def run(self, job_id: JobId) -> None:
        """Run (or recover) the job until it reaches a terminal status."""
        ...


class CanaryPort(Protocol):
    """``reliability.CanaryRunner`` (06 B5.1)."""

    async def run(self, mode: CanaryMode) -> CanaryRun | None:
        """One known-answer search; ``None`` when disabled or a run started under 60 s ago."""
        ...


class SchemaTools(Protocol):
    """Alembic access (05 §11) without importing ``storage`` into the CLI."""

    async def current_revision(self) -> str | None:
        """The revision stored in the database (``None`` for an empty database)."""
        ...

    def head_revision(self) -> str | None:
        """The head revision of the migration scripts."""
        ...

    async def upgrade(self) -> None:
        """Apply every migration up to head."""
        ...

    def upgrade_sql(self) -> str:
        """The SQL of the upgrade to head, without applying anything (offline mode)."""
        ...


class Diagnostics(Protocol):
    """The environment checks of ``doctor`` that need infrastructure (07 §13.1)."""

    async def database(self) -> CheckResult:
        """Connect, ``SELECT 1``, server version (fail below PostgreSQL 16)."""
        ...

    async def migrations(self) -> CheckResult:
        """Alembic current versus head."""
        ...

    async def chrome(self) -> CheckResult:
        """Launch the installed Chrome headless, open ``about:blank``, close."""
        ...

    async def dns(self) -> CheckResult:
        """Resolve the Google and Nominatim hosts and look up the MX of ``gmail.com``."""
        ...


@dataclass(frozen=True, slots=True)
class CliRuntime:
    """A view over the 06 container built with ``role="cli"``.

    ``health`` is the ``HealthRepo`` used for the worker-alive check (07-CR7 reads
    ``last_worker_seen``); ``geocoder`` resolves ``canary --city``. ``UserRepo`` arrives with
    Phase 2 (08).
    """

    settings: Settings
    clock: Clock
    job_service: JobServicePort
    runner: JobRunnerPort
    jobs: JobRepo
    businesses: BusinessRepo
    exporter: Exporter
    crawler: SiteCrawler
    health: HealthRepo
    canary: CanaryPort
    geocoder: Geocoder


class Interrupts(Protocol):
    """Ctrl-C handling during a run (07 §14.5)."""

    def install(self) -> AbstractContextManager[None]:
        """Route SIGINT here while the context is open (call inside the running loop)."""
        ...

    @property
    def requested(self) -> bool:
        """Whether the first Ctrl-C has been received."""
        ...


class ImportResultView(Protocol):
    """What an open-data import reports."""

    @property
    def area(self) -> str:
        """The imported area's label."""
        ...

    @property
    def places(self) -> int:
        """How many places were stored."""
        ...

    @property
    def file(self) -> Path:
        """The data file that was read."""
        ...

    @property
    def skipped(self) -> int:
        """How many lines of the file could not be used."""
        ...


class OvertureImportPort(Protocol):
    """``bootstrap.OvertureImport``."""

    async def run(
        self, location: LocationSpec, *, file: Path | None, data_dir: Path, source: str
    ) -> ImportResultView:
        """Import the places of ``location``."""
        ...


def _no_overture(_settings: Settings) -> AbstractAsyncContextManager[OvertureImportPort]:
    msg = "this CLI was built without the open-data importer"
    raise ConfigError(msg)


@dataclass(frozen=True, slots=True)
class CliFactories:
    """Everything a command obtains from outside the CLI; tests pass fakes."""

    settings: Callable[[], Settings]
    runtime: Callable[[Settings], AbstractAsyncContextManager[CliRuntime]]
    schema: Callable[[Settings], AbstractAsyncContextManager[SchemaTools]]
    diagnostics: Callable[[Settings], AbstractAsyncContextManager[Diagnostics]]
    interrupts: Callable[[], Interrupts]
    stdin_is_interactive: Callable[[], bool]
    stderr_is_tty: Callable[[], bool]
    configure_logging: Callable[[int], None]
    overture: Callable[[Settings], AbstractAsyncContextManager[OvertureImportPort]] = _no_overture


def run_async[T](coro: Coroutine[object, object, T]) -> T:
    """Run one command coroutine to completion on a fresh event loop."""
    return asyncio.run(coro)
