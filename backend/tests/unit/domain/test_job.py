import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    BBoxLocation,
    CollectMode,
    EnrichMode,
    GridOptions,
    Job,
    JobSpec,
    JobStatus,
    PlanEstimate,
    StopReason,
)
from tests.fakes.factories import make_job, make_job_spec, make_progress


def test_job_spec_defaults() -> None:
    spec = make_job_spec()
    assert spec.language == "en"
    assert spec.collect_mode is CollectMode.HYBRID
    assert spec.enrich_mode is EnrichMode.KEY_PAGES
    assert spec.verify_emails is True
    assert spec.detect_tech is True
    assert spec.max_results is None
    assert spec.max_duration_s == 3600
    assert spec.grid == GridOptions()
    assert spec.score_profile == "default"
    assert isinstance(spec.location, BBoxLocation)


def test_grid_options_defaults() -> None:
    grid = GridOptions()
    assert grid.initial_cell_km is None
    assert (grid.max_depth, grid.saturation_threshold, grid.max_cells) == (4, 100, 400)
    assert grid.strict_clip is True
    with pytest.raises(ValidationError):
        GridOptions(initial_cell_km=0)


def test_keywords_stripped_and_deduplicated_in_order() -> None:
    spec = make_job_spec(keywords=["  dentist ", "clinic", "dentist", "clinic  "])
    assert spec.keywords == ("dentist", "clinic")


@pytest.mark.parametrize("keyword", ["ab", "x" * 120, "  ab  "])
def test_keyword_length_bounds_accepted(keyword: str) -> None:
    assert make_job_spec(keywords=[keyword]).keywords == (keyword.strip(),)


@pytest.mark.parametrize("keyword", ["a", " a ", "x" * 121, "   "])
def test_keyword_length_bounds_rejected(keyword: str) -> None:
    with pytest.raises(ValidationError, match="characters after stripping"):
        make_job_spec(keywords=[keyword])


def test_keyword_count_bounds() -> None:
    assert len(make_job_spec(keywords=[f"kw{i}" for i in range(20)]).keywords) == 20
    assert len(make_job_spec(keywords=[f"kw{i % 20}" for i in range(25)]).keywords) == 20
    with pytest.raises(ValidationError, match="distinct keywords"):
        make_job_spec(keywords=[f"kw{i}" for i in range(21)])
    with pytest.raises(ValidationError, match="distinct keywords"):
        make_job_spec(keywords=[])


def test_job_spec_rejects_bad_language_and_limits() -> None:
    with pytest.raises(ValidationError):
        make_job_spec(language="EN")
    with pytest.raises(ValidationError):
        make_job_spec(max_results=0)
    with pytest.raises(ValidationError):
        make_job_spec(max_duration_s=0)


def test_job_spec_json_round_trip() -> None:
    spec = make_job_spec(
        keywords=["dentist", "orthodontist"],
        location={"kind": "radius", "center": {"lat": 23.8, "lng": 90.4}, "radius_m": 5000},
        max_results=100,
        grid={"initial_cell_km": 2.0, "max_depth": 2},
    )
    assert JobSpec.model_validate_json(spec.model_dump_json()) == spec


@pytest.mark.parametrize(
    ("status", "stop_reason", "error"),
    [
        (JobStatus.PENDING, None, None),
        (JobStatus.RUNNING, None, None),
        (JobStatus.COMPLETED, None, None),
        (JobStatus.PARTIAL, StopReason.BLOCKED, None),
        (JobStatus.CANCELLED, StopReason.CANCELLED, None),
        (JobStatus.FAILED, None, "boom"),
    ],
)
def test_job_status_field_combinations_accepted(
    status: JobStatus, stop_reason: StopReason | None, error: str | None
) -> None:
    job = make_job(status=status, stop_reason=stop_reason, error=error)
    assert job.status is status


@pytest.mark.parametrize(
    ("status", "stop_reason", "error", "match"),
    [
        (JobStatus.PARTIAL, None, None, "stop_reason"),
        (JobStatus.CANCELLED, None, None, "stop_reason"),
        (JobStatus.COMPLETED, StopReason.BLOCKED, None, "stop_reason"),
        (JobStatus.FAILED, None, None, "error"),
        (JobStatus.RUNNING, None, "boom", "error"),
        (JobStatus.PARTIAL, StopReason.BLOCKED, "boom", "error"),
    ],
)
def test_job_status_field_combinations_rejected(
    status: JobStatus, stop_reason: StopReason | None, error: str | None, match: str
) -> None:
    with pytest.raises(ValidationError, match=match):
        make_job(status=status, stop_reason=stop_reason, error=error)


def test_job_json_round_trip() -> None:
    job = make_job(
        status=JobStatus.PARTIAL,
        stop_reason=StopReason.MAX_DURATION,
        progress=make_progress(cells_total=4, cells_done=3),
        started_at="2026-01-01T01:00:00+06:00",
    )
    restored = Job.model_validate_json(job.model_dump_json())
    assert restored == job
    assert restored.started_at is not None
    assert restored.started_at.utcoffset() is not None


def test_progress_counts_non_negative() -> None:
    with pytest.raises(ValidationError):
        make_progress(cells_done=-1)


def test_plan_estimate_low_not_above_high() -> None:
    fields = {"cells": 4, "searches": 8, "warnings": ()}
    PlanEstimate.model_validate({**fields, "est_duration_s_low": 5, "est_duration_s_high": 5})
    with pytest.raises(ValidationError, match="must not exceed"):
        PlanEstimate.model_validate({**fields, "est_duration_s_low": 6, "est_duration_s_high": 5})
