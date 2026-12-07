"""Per-job drift accounting and the trip-wire (06 B5.5)."""

import uuid

from leadatlas.domain import (
    DetailResult,
    DriftSource,
    JobId,
    JobStage,
    Settings,
)
from leadatlas.reliability import DriftCounter, DriftRecorder, TripWire
from tests.fakes import FakeClock, InMemoryHealthRepo
from tests.fakes.factories import make_collect_result
from tests.unit.reliability.canary_support import full_place, good_result
from tests.unit.reliability.support import SequentialIds

JOB = JobId(uuid.UUID(int=7))
SETTINGS = Settings()


def counter() -> DriftCounter:
    return DriftCounter.from_settings(JobStage.COLLECTING, SETTINGS)


def test_counter_adds_collect_and_detail_results() -> None:
    c = counter()
    c.add_collect(good_result(3, fallback_hits={"rating": 2}, warnings=("w",)))
    c.add_collect(make_collect_result(full_place(9, website_url=None), fallback_hits={"rating": 1}))
    c.add_detail(DetailResult(place=full_place(10), fallback_hits={"name": 1}, warnings=("x", "y")))
    assert c.places == 5
    assert c.fill["website_url"] == 4
    assert c.fill["ids"] == 5
    assert dict(c.fallback_hits) == {"rating": 3, "name": 1}
    assert c.warnings == 3
    assert c.fill_rate("website_url") == 0.8


def test_trip_wire_fields_always_tracked() -> None:
    c = DriftCounter(JobStage.COLLECTING, ["name"])
    c.add_collect(good_result(2))
    assert c.fill["location"] == 2
    assert c.fill["primary_category"] == 2


def test_drift_tripwire() -> None:
    wire = TripWire.from_settings(SETTINGS)
    c = counter()
    c.add_collect(make_collect_result(*(full_place(i, location=None) for i in range(39))))
    assert not wire.tripped(c)
    c.add_collect(make_collect_result(full_place(39, location=None)))
    assert wire.tripped(c)
    healthy = counter()
    healthy.add_collect(good_result(50))
    assert not wire.tripped(healthy)
    hollow_category = counter()
    hollow_category.add_collect(
        make_collect_result(*(full_place(i, primary_category=None) for i in range(40)))
    )
    assert wire.tripped(hollow_category)


async def test_recorder_writes_job_samples() -> None:
    health = InMemoryHealthRepo()
    recorder = DriftRecorder(health, FakeClock(), TripWire.from_settings(SETTINGS), SequentialIds())
    c = DriftCounter.from_settings(JobStage.DETAILING, SETTINGS)
    c.add_collect(good_result(2, fallback_hits={"name": 1}))
    sample = await recorder.record_job(JOB, c)
    assert sample.source is DriftSource.JOB
    assert sample.id == uuid.UUID(int=1)
    assert sample.ref_id == str(JOB)
    assert sample.stage is JobStage.DETAILING
    assert (sample.places, sample.fill["name"], sample.fallback_hits["name"]) == (2, 2, 1)
    assert not sample.format_changed
    changed = await recorder.record_format_changed(JOB, c)
    assert changed.format_changed
    assert health.drift_samples == [sample, changed]
    assert not recorder.tripped(c)
