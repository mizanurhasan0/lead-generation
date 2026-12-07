"""The public API of ``leadatlas.export`` names nothing that belongs to another package (D5).

The queue task that runs stored exports is ``jobs.TASK_RUN_EXPORT``'s alone. ``export`` receives
its name through ``ExportServiceDeps.task`` and builds dedup keys from it.
"""

import uuid

import leadatlas.export
from leadatlas.domain import ExportId
from leadatlas.export import ExportServiceDeps, dedup_key

EXPORT_ID = ExportId(uuid.UUID("3f2a9c1e-0000-4000-8000-000000000001"))


def test_export_does_not_declare_the_queue_task() -> None:
    assert not hasattr(leadatlas.export, "TASK_RUN_EXPORT")
    assert "TASK_RUN_EXPORT" not in leadatlas.export.__all__


def test_dedup_key_is_built_from_the_injected_task_name() -> None:
    assert dedup_key("run_export", EXPORT_ID) == f"run_export:{EXPORT_ID}"


def test_service_dependencies_carry_the_task_name() -> None:
    assert "task" in ExportServiceDeps.__dataclass_fields__
