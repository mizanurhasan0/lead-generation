"""The ``run_export`` task and the export-file cleanup chore (07 §6.2, §6.3; 06 A7.3).

``ExportService`` owns the task body and the cleanup; this module only builds it from the
container and adapts it to the queue's handler shape.
"""

from collections.abc import Mapping
from typing import Protocol

import structlog

from leadatlas.domain import Exporter, JsonValue, Settings
from leadatlas.export import ExportService, ExportServiceDeps, LeadExporter
from leadatlas.jobs import TASK_RUN_EXPORT, TaskHandler
from leadatlas.jobs.container import Container
from leadatlas.jobs.queue import ClaimedTask


class ExportTaskService(Protocol):
    """What the ``run_export`` handler needs from ``ExportService``."""

    async def handle(self, payload: Mapping[str, JsonValue], *, attempt: int) -> None:
        """Run the export of ``payload``; ``attempt`` counts this delivery (1 = first)."""


def build_exporter(settings: Settings) -> LeadExporter:
    """The ``Exporter`` port over ``export_batch_rows`` and ``export_csv_excel_text``."""
    return LeadExporter(
        batch_rows=settings.export_batch_rows, csv_excel_text=settings.export_csv_excel_text
    )


def build_export_service(container: Container, exporter: Exporter) -> ExportService:
    """``ExportService`` over the container's repositories, queue and clock.

    The queue backend is the live-task probe: its ``has_live`` decides whether a ``running``
    export still has a task (07 §6.3 step 3). ``export`` declares no task name, so the one
    registered for ``run_export`` (``jobs.TASK_RUN_EXPORT``) is handed over as ``task``.
    """
    settings = container.settings
    return ExportService(
        ExportServiceDeps(
            exports=container.repos.exports,
            businesses=container.repos.businesses,
            maintenance=container.repos.maintenance,
            live_tasks=container.queue,
            task=TASK_RUN_EXPORT,
            exporter=exporter,
            clock=container.clock,
            export_dir=settings.export_dir,
            ttl_s=settings.export_ttl_s,
        )
    )


def run_export_handler(service: ExportTaskService) -> TaskHandler:
    """Handler of ``run_export``: ``service.handle(payload, attempt=task.attempt)``."""

    async def handle(payload: Mapping[str, JsonValue], task: ClaimedTask) -> None:
        with structlog.contextvars.bound_contextvars(task_id=task.id, attempt=task.attempt):
            await service.handle(payload, attempt=task.attempt)

    return handle
