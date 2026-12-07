"""The ``run_export`` task of the composition root (R5.3): registration, handler and cleanup.

The container is built with the real maps factory (nothing launches Chrome) and an unreachable
database; every call that would reach the database is replaced at the class.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

import leadatlas.bootstrap
from leadatlas.domain import Exporter, InvalidInput, JsonValue
from leadatlas.export import MAX_ATTEMPTS, ExportService, ExportServiceDeps, LeadExporter
from leadatlas.jobs import TASK_RUN_CANARY, TASK_RUN_EXPORT
from leadatlas.jobs.queue import ClaimedTask
from tests.unit.jobs.bootstrap_support import settings

EXPORT_ID = "3f2a9c1e-0000-4000-8000-000000000001"
PAYLOAD: Mapping[str, JsonValue] = {"export_id": EXPORT_ID}
CHORES = ["canary", "breaker_sweep", "export_cleanup"]
"""The maintenance chores of the worker, in the order the composition root appends them."""


def claimed(attempt: int) -> ClaimedTask:
    return ClaimedTask(id=7, task=TASK_RUN_EXPORT, payload=PAYLOAD, attempt=attempt, dedup_key=None)


class RecordingService:
    """Stands in for ``ExportService``; records every ``(payload, attempt)``."""

    def __init__(self) -> None:
        self.calls: list[tuple[Mapping[str, JsonValue], int]] = []

    async def handle(self, payload: Mapping[str, JsonValue], *, attempt: int) -> None:
        self.calls.append((payload, attempt))


async def test_handler_passes_the_payload_and_the_task_attempt() -> None:
    service = RecordingService()
    await leadatlas.bootstrap.run_export_handler(service)(PAYLOAD, claimed(2))
    assert service.calls == [(PAYLOAD, 2)]


async def test_run_export_is_registered_with_its_name_slot_and_attempts() -> None:
    container = leadatlas.bootstrap.build_container(settings(), "worker")
    await container.aclose()
    registered = container.registry.get(TASK_RUN_EXPORT)
    assert registered is not None
    assert registered.name == TASK_RUN_EXPORT == "run_export"
    assert registered.slot == "aux"
    assert registered.max_attempts == MAX_ATTEMPTS == 3
    assert container.registry.names("job") == ("run_job",)
    assert container.registry.names("aux") == (TASK_RUN_CANARY, TASK_RUN_EXPORT)
    assert [name for name, _ in container.chores] == CHORES


async def test_registered_handler_reaches_the_export_service() -> None:
    """A malformed payload is refused by the service's own validation, before any storage."""
    container = leadatlas.bootstrap.build_container(settings(), "worker")
    await container.aclose()
    registered = container.registry.get(TASK_RUN_EXPORT)
    assert registered is not None
    with pytest.raises(InvalidInput, match="export_id"):
        await registered.handler({"export_id": "not-a-uuid"}, claimed(1))


async def test_container_exposes_an_exporter_built_from_the_settings() -> None:
    cfg = settings(export_batch_rows=7, export_csv_excel_text=False)
    container = leadatlas.bootstrap.build_container(cfg, "cli")
    exporter = container.exporter
    assert isinstance(exporter, LeadExporter)
    assert (exporter._batch_rows, exporter._excel_text) == (7, False)
    port: Exporter = exporter  # the static proof that the CLI runtime receives the port
    assert port is not None
    await container.aclose()


async def test_api_role_has_no_exporter() -> None:
    container = leadatlas.bootstrap.build_container(settings(), "api")
    assert container.exporter is None
    await container.aclose()


async def test_export_service_dependencies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[ExportServiceDeps] = []

    def capture(self: ExportService, deps: ExportServiceDeps) -> None:
        del self
        seen.append(deps)

    monkeypatch.setattr(ExportService, "__init__", capture)
    cfg = settings(export_dir=tmp_path, export_ttl_s=99)
    container = leadatlas.bootstrap.build_container(cfg, "worker")
    await container.aclose()
    assert len(seen) == 1
    deps = seen[0]
    assert deps.exports is container.repos.exports
    assert deps.businesses is container.repos.businesses
    assert deps.maintenance is container.repos.maintenance
    assert deps.live_tasks is container.queue
    assert deps.task == TASK_RUN_EXPORT  # the one definition, handed over by the composition root
    assert deps.exporter is container.exporter
    assert deps.clock is container.clock
    assert (deps.export_dir, deps.ttl_s) == (tmp_path, 99)


async def test_cleanup_chore_sweeps_export_files_with_the_container_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    swept: list[datetime] = []

    async def cleanup(self: ExportService, now: datetime) -> int:
        del self
        swept.append(now)
        return 0

    monkeypatch.setattr(ExportService, "cleanup_files", cleanup)
    container = leadatlas.bootstrap.build_container(settings(), "worker")
    chores = dict(container.chores)
    await container.aclose()
    before = container.clock.now()
    await chores["export_cleanup"]()
    assert len(swept) == 1
    assert swept[0].utcoffset() == UTC.utcoffset(swept[0])
    assert 0 <= (swept[0] - before).total_seconds() < 60
