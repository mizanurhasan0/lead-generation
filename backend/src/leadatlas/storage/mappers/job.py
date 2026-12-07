"""Mapping between job / cell rows and ``Job``, ``Cell``, ``CellRecord`` (05-storage.md 13)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from leadatlas.domain.enums import CellStatus, JobStage, TruncationReason
from leadatlas.domain.models import Cell, CellRecord, GeoArea, Job, JobSpec, Progress

SPEC_VERSION = 1


def upgrade_spec(spec: Mapping[Any, Any], version: int) -> dict[str, Any]:
    """Bring a stored ``spec`` up to the current ``JobSpec`` shape.

    Version 1 is the current shape; later versions add their upgrade steps here.
    """
    if version != SPEC_VERSION:
        msg = f"unsupported job spec_version {version}"
        raise ValueError(msg)
    return dict(spec)


def spec_to_json(spec: JobSpec) -> dict[str, Any]:
    """The spec as stored in ``job.spec``."""
    return spec.model_dump(mode="json")


def area_to_json(area: GeoArea) -> dict[str, Any]:
    """The area as stored in ``job.area``."""
    return area.model_dump(mode="json")


def progress_to_json(progress: Progress) -> dict[str, Any]:
    """The progress as stored in ``job.progress``."""
    return progress.model_dump(mode="json")


def initial_progress(now: datetime) -> Progress:
    """All counters zero in the ``QUEUED`` stage."""
    return Progress(stage=JobStage.QUEUED, updated_at=now)


def row_to_job(row: Mapping[Any, Any]) -> Job:
    """The ``job`` row as a ``Job``; the stored spec is upgraded by ``spec_version`` first."""
    spec = JobSpec.model_validate(upgrade_spec(row["spec"], row["spec_version"]))
    return Job.model_validate(
        {
            "id": row["id"],
            "spec": spec,
            "status": row["status"],
            "stop_reason": row["stop_reason"],
            "error": row["error"],
            "progress": Progress.model_validate(row["progress"]),
            "area": None if row["area"] is None else GeoArea.model_validate(row["area"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }
    )


def cell_columns(cells: Sequence[Cell]) -> dict[str, list[Any]]:
    """Column-wise arrays of ``cells`` for the ``unnest`` insert of ``add_cells``."""
    return {
        "cell_ids": [str(c.id) for c in cells],
        "parents": [None if c.parent_id is None else str(c.parent_id) for c in cells],
        "depths": [c.depth for c in cells],
        "zooms": [c.zoom for c in cells],
        "min_lats": [c.bbox.min_lat for c in cells],
        "min_lngs": [c.bbox.min_lng for c in cells],
        "max_lats": [c.bbox.max_lat for c in cells],
        "max_lngs": [c.bbox.max_lng for c in cells],
        "center_lats": [c.center.lat for c in cells],
        "center_lngs": [c.center.lng for c in cells],
    }


def row_to_cell(row: Mapping[Any, Any]) -> Cell:
    """The stored geometry of a ``job_cell`` row as a ``Cell``."""
    return Cell.model_validate(
        {
            "id": row["cell_id"],
            "bbox": {
                "min_lat": row["min_lat"],
                "min_lng": row["min_lng"],
                "max_lat": row["max_lat"],
                "max_lng": row["max_lng"],
            },
            "center": {"lat": row["center_lat"], "lng": row["center_lng"]},
            "zoom": row["zoom"],
            "depth": row["depth"],
            "parent_id": row["parent_cell_id"],
        }
    )


def row_to_cell_record(row: Mapping[Any, Any]) -> CellRecord:
    """A ``job_cell`` row as a ``CellRecord``."""
    return CellRecord(
        keyword=row["keyword"],
        cell=row_to_cell(row),
        status=CellStatus(row["status"]),
        attempts=row["attempts"],
        found=row["found"],
        new=row["new_count"],
        truncated_reason=(
            None if row["truncated_reason"] is None else TruncationReason(row["truncated_reason"])
        ),
        claimed_at=row["claimed_at"],
        finished_at=row["finished_at"],
    )
