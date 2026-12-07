import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    CellRecord,
    CellStatus,
    GridOptions,
    Job,
    JobCounts,
    JobStage,
    Progress,
    TruncationReason,
)
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_area, make_cell, make_job, make_job_spec, make_progress


@pytest.mark.parametrize(
    "fields",
    [
        {"initial_cell_km": 0.2},
        {"initial_cell_km": 50},
        {"max_depth": 0},
        {"max_depth": 8},
        {"max_cells": 1},
        {"max_cells": 5000},
        {"saturation_threshold": 1},
        {"saturation_threshold": 200},
    ],
)
def test_grid_options_ranges_accepted(fields: dict[str, float]) -> None:
    assert GridOptions.model_validate(fields) is not None


@pytest.mark.parametrize(
    "fields",
    [
        {"initial_cell_km": 0.19},
        {"initial_cell_km": 50.1},
        {"max_depth": 9},
        {"max_cells": 0},
        {"max_cells": 5001},
        {"saturation_threshold": 0},
        {"saturation_threshold": 201},
    ],
)
def test_grid_options_ranges_rejected(fields: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        GridOptions.model_validate(fields)


def test_job_spec_country_hint() -> None:
    assert make_job_spec().country_code is None
    assert make_job_spec(country_code="BD").country_code == "BD"
    city = {"kind": "city", "name": "Dhaka", "country_code": "BD"}
    assert make_job_spec(location=city, country_code="BD").country_code == "BD"
    assert make_job_spec(location={"kind": "city", "name": "Dhaka"}, country_code="BD")
    with pytest.raises(ValidationError, match="conflicts"):
        make_job_spec(location=city, country_code="IN")
    with pytest.raises(ValidationError):
        make_job_spec(country_code="bd")


def test_progress_counters_default_to_zero() -> None:
    progress = Progress(stage=JobStage.QUEUED, updated_at=DEFAULT_START)
    assert progress.cells_truncated == 0
    assert progress == make_progress()
    with pytest.raises(ValidationError):
        make_progress(cells_truncated=-1)


def test_job_area_round_trip() -> None:
    job = make_job(area=make_area(radius_m=5000))
    assert job.area is not None
    assert job.area.radius_m == 5000
    assert Job.model_validate_json(job.model_dump_json()) == job
    assert make_job().area is None


def test_job_counts_defaults_and_lookup() -> None:
    counts = JobCounts(cells={CellStatus.DONE: 3}, cells_by_keyword={"dentist": 9})
    assert counts.cell_count(CellStatus.DONE) == 3
    assert counts.cell_count(CellStatus.BLOCKED) == 0
    assert JobCounts().results_in_area == 0
    with pytest.raises(TypeError):
        counts.cells[CellStatus.DONE] = 4  # type: ignore[index]  # mutation must fail
    with pytest.raises(ValidationError):
        JobCounts(cells={CellStatus.DONE: -1})
    with pytest.raises(ValidationError):
        JobCounts(results_new=-1)


def test_cell_record_truncation_only_on_done() -> None:
    done = CellRecord(
        keyword="dentist",
        cell=make_cell(),
        status=CellStatus.DONE,
        truncated_reason=TruncationReason.MAX_DEPTH,
    )
    assert done.attempts == 0
    assert done.truncated_reason is TruncationReason.MAX_DEPTH
    assert CellRecord.model_validate_json(done.model_dump_json()) == done
    with pytest.raises(ValidationError, match="only a done cell"):
        CellRecord(
            keyword="dentist",
            cell=make_cell(),
            status=CellStatus.SPLIT,
            truncated_reason=TruncationReason.MAX_CELLS,
        )
