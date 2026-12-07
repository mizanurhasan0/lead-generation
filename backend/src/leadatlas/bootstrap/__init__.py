"""Composition root: every port wired to its real implementation (06 A9).

``build_container(settings, role)`` with ``role`` in ``worker``, ``api``, ``cli``. The API process
never drives a browser and never calls Google, so it gets no ``Deps`` and no ``JobRunner``.
Tests never call this; they build ``Deps`` from ``tests/fakes``.

This package is the single composition root: its modules are imported only here. The maps
collectors arrive through the ``maps`` factory (``MapsFactory``), whose production default is
``build_maps_ports``; tests inject scripted fakes.

The CLI reaches all of this through three entry points it imports by name:
``open_cli_runtime``, ``open_schema_tools`` and ``open_diagnostics`` (07 §16). This package never
imports ``leadatlas.cli``; ``cli.runtime`` holds the CLI's own view of the same shapes.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from leadatlas.bootstrap.cli_logging import configure_cli_logging
from leadatlas.bootstrap.cli_runtime import CliRuntime
from leadatlas.bootstrap.diagnostics import DoctorDiagnostics, open_diagnostics
from leadatlas.bootstrap.export_task import (
    build_export_service,
    build_exporter,
    run_export_handler,
)
from leadatlas.bootstrap.maps_ports import build_maps_ports
from leadatlas.bootstrap.open_data import (
    ImportResult,
    LeadBoard,
    OvertureImport,
    open_lead_board,
    open_overture_import,
)
from leadatlas.bootstrap.pipeline import Shared, base_container, wire_pipeline
from leadatlas.bootstrap.schema_tools import AlembicSchemaTools, open_schema_tools
from leadatlas.domain import CheckLevel, CheckResult, Settings
from leadatlas.export import MAX_ATTEMPTS
from leadatlas.jobs import TASK_RUN_CANARY, TASK_RUN_EXPORT, TASK_RUN_JOB, Deps, JobRunner
from leadatlas.jobs.container import (
    Container,
    MapsContext,
    MapsFactory,
    MapsPorts,
    Role,
)
from leadatlas.jobs.tasks import job_dead_letter, run_canary_handler, run_job_handler
from leadatlas.reliability import CanaryDeps, CanaryRunner, CanaryScheduler, new_uuid

__all__ = [
    "AlembicSchemaTools",
    "CheckLevel",
    "CheckResult",
    "CliRuntime",
    "Container",
    "DoctorDiagnostics",
    "ImportResult",
    "LeadBoard",
    "MapsContext",
    "MapsFactory",
    "MapsPorts",
    "OvertureImport",
    "Role",
    "build_container",
    "build_maps_ports",
    "configure_cli_logging",
    "open_cli_runtime",
    "open_diagnostics",
    "open_lead_board",
    "open_overture_import",
    "open_schema_tools",
    "run_export_handler",
]


def build_container(
    settings: Settings, role: Role, *, maps: MapsFactory = build_maps_ports
) -> Container:
    """Wire every port for ``role``."""
    container, shared = base_container(settings, role)
    if role == "api":
        return container
    deps, runner = wire_pipeline(container, shared, maps)
    _register_tasks(container, deps, runner, shared)
    _register_export(container)
    return container


@asynccontextmanager
async def open_cli_runtime(settings: Settings) -> AsyncIterator[CliRuntime]:
    """The runtime the CLI commands run on: a ``cli`` container, checked and closed.

    The database must be reachable (``StorageError``) and at the head migration
    (``SchemaNotCurrentError``); only bad settings raise ``ConfigError``. Everything the
    container opened is closed on exit, also when no runtime was ever yielded.
    """
    container = build_container(settings, "cli")
    try:
        await container.check_schema()
        yield _runtime_of(container)
    finally:
        await container.aclose()


def _runtime_of(container: Container) -> CliRuntime:
    """The CLI's view of a ``cli`` container."""
    deps, runner, exporter, canary = (
        container.deps,
        container.runner,
        container.exporter,
        container.canary,
    )
    if deps is None or runner is None or exporter is None or canary is None:
        # Only the "api" role leaves these unset, and no runtime is built for it.
        msg = 'a "cli" container has a pipeline, an exporter and a canary runner'
        raise RuntimeError(msg)
    return CliRuntime(
        settings=container.settings,
        clock=container.clock,
        job_service=container.job_service,
        runner=runner,
        jobs=container.repos.jobs,
        businesses=container.repos.businesses,
        exporter=exporter,
        crawler=deps.crawler,
        health=container.repos.health,
        canary=canary,
        geocoder=container.geocoder,
    )


def _register_tasks(container: Container, deps: Deps, runner: JobRunner, shared: Shared) -> None:
    """Register the job and canary tasks and append their chores to the maintenance loop."""
    settings, registry = container.settings, container.registry
    proxies = shared.proxies
    registry.register(
        TASK_RUN_JOB,
        run_job_handler(runner, None if proxies is None else proxies.rebuild),
        max_attempts=3,
        slot="job",
        on_dead=job_dead_letter(deps.jobs, deps.signals),
    )
    canary = CanaryRunner(
        CanaryDeps(
            clock=deps.clock,
            rng=shared.rng,
            settings=settings,
            health=deps.health,
            jobs=deps.jobs,
            breaker=deps.breaker,
            limiter=deps.limiter,
            collectors=deps.collectors,
            detail=deps.detail,
            search_gate=deps.gates.google_search,
            detail_gate=deps.gates.google_detail,
            new_id=new_uuid,
        )
    )
    registry.register(TASK_RUN_CANARY, run_canary_handler(canary), max_attempts=1, slot="aux")
    container.canary = canary
    scheduler = CanaryScheduler(deps.health, container.queue, deps.clock, shared.rng, settings)
    container.chores.append(("canary", lambda: scheduler.due(deps.clock.now())))
    container.chores.append(("breaker_sweep", shared.breaker.sweep))


def _register_export(container: Container) -> None:
    """The ``run_export`` task, the exporter the CLI uses, and the cleanup chore (07 §6)."""
    container.exporter = build_exporter(container.settings)
    service = build_export_service(container, container.exporter)
    container.registry.register(
        TASK_RUN_EXPORT, run_export_handler(service), max_attempts=MAX_ATTEMPTS, slot="aux"
    )
    clock = container.clock
    container.chores.append(("export_cleanup", lambda: service.cleanup_files(clock.now())))
