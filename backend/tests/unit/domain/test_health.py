import uuid
from datetime import timedelta

import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    BlockEvent,
    BlockKind,
    BreakerRecord,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    CanaryRun,
    DriftSample,
    DriftSource,
    FailureCause,
    JobId,
    JobSignal,
    JobSignalType,
    JobStage,
    QueueStats,
)
from leadatlas.domain.base import FrozenMap
from tests.fakes.clock import DEFAULT_START

LATER = DEFAULT_START + timedelta(seconds=300)


def test_breaker_record_defaults_and_open_state() -> None:
    record = BreakerRecord(target="google.search", updated_at=DEFAULT_START)
    assert (record.state, record.multiplier, record.consecutive_failures) == (
        BreakerState.CLOSED,
        1,
        0,
    )
    opened = BreakerRecord(
        target="google.search",
        state=BreakerState.OPEN,
        last_cause=FailureCause.CAPTCHA,
        opened_at=DEFAULT_START,
        open_until=LATER,
        updated_at=DEFAULT_START,
    )
    assert BreakerRecord.model_validate_json(opened.model_dump_json()) == opened


@pytest.mark.parametrize(
    ("fields", "match"),
    [
        ({"state": "open"}, "open breaker"),
        ({"trials_started": 1, "trials_succeeded": 2}, "trials_succeeded"),
        ({"multiplier": 0}, "multiplier"),
        ({"target": ""}, "target"),
    ],
)
def test_breaker_record_rejects(fields: dict[str, object], match: str) -> None:
    base = {"target": "site:a.example", "updated_at": DEFAULT_START}
    with pytest.raises(ValidationError, match=match):
        BreakerRecord.model_validate({**base, **fields})


def test_canary_run_and_ratios() -> None:
    run = CanaryRun(
        id=uuid.UUID(int=1),
        mode=CanaryMode.FAST,
        started_at=DEFAULT_START,
        outcome=CanaryOutcome.PASS,
        fill_rates={"name": 1.0, "rating": 0.7},
        next_due_at=LATER,
    )
    assert isinstance(run.fill_rates, FrozenMap)
    assert run.reasons == ()
    assert CanaryRun.model_validate_json(run.model_dump_json()) == run
    with pytest.raises(ValidationError):
        CanaryRun.model_validate({**run.model_dump(), "fill_rates": {"name": 1.5}})


def test_drift_sample_counts() -> None:
    sample = DriftSample(
        id=uuid.UUID(int=2),
        source=DriftSource.JOB,
        ref_id="job-1",
        stage=JobStage.COLLECTING,
        recorded_at=DEFAULT_START,
        places=40,
        fill={"location": 40},
        fallback_hits={"address.city": 3},
    )
    assert sample.format_changed is False
    with pytest.raises(ValidationError):
        DriftSample.model_validate({**sample.model_dump(), "fill": {"location": -1}})


def test_block_event_queue_stats_and_signal() -> None:
    event = BlockEvent(target="google.search", kind=BlockKind.TIMEOUT, observed_at=DEFAULT_START)
    assert event.job_id is None
    stats = QueueStats(ready={"run_job": 1})
    assert stats.dead_24h == 0
    with pytest.raises(ValidationError):
        QueueStats(oldest_ready_age_s=-1.0)
    signal = JobSignal(
        job_id=JobId(uuid.UUID(int=3)),
        type=JobSignalType.CELL,
        data={"cell_id": "c1", "found": 4, "nested": {"ok": [True, None]}},
    )
    assert signal.data["found"] == 4
    assert JobSignal.model_validate_json(signal.model_dump_json()) == signal
    assert JobSignal(job_id=signal.job_id, type=JobSignalType.STATUS).data == {}
