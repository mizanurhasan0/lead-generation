"""Health levels: each row of 06 B5.4 and B6 yields the stated level."""

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta

import pytest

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
    JsonValue,
    QueueStats,
    Settings,
    StorageError,
)
from leadatlas.reliability import HealthLevel, HealthService
from leadatlas.reliability.health_rules import (
    blocks_health,
    breakers_health,
    canary_mode_health,
    parser_health,
    queue_health,
    worker_health,
)
from tests.fakes import DEFAULT_START, FakeClock, InMemoryHealthRepo

T0 = DEFAULT_START
S = Settings()
OK, WARN, CRIT = HealthLevel.OK, HealthLevel.WARN, HealthLevel.CRITICAL
FULL = {"name": 50, "ids": 50, "location": 50, "primary_category": 50, "address.full": 50}


def ago(seconds: float) -> datetime:
    return T0 - timedelta(seconds=seconds)


def crun(outcome: CanaryOutcome, at: float = 0.0, **fields: object) -> CanaryRun:
    started = T0 - timedelta(seconds=at)
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "mode": CanaryMode.FAST,
        "started_at": started,
        "outcome": outcome,
        "next_due_at": started,
    }
    return CanaryRun.model_validate({**base, **fields})


def sample(places: int = 50, at: float = 0.0, **fields: object) -> DriftSample:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "source": DriftSource.JOB,
        "recorded_at": T0 - timedelta(seconds=at),
        "places": places,
        "fill": FULL,
    }
    return DriftSample.model_validate({**base, **fields})


P, W, F = CanaryOutcome.PASS, CanaryOutcome.WARN, CanaryOutcome.FAIL


@pytest.mark.parametrize(
    ("runs", "level"),
    [
        ([], OK),
        ([crun(P)], OK),
        ([crun(F, format_changed=True)], CRIT),
        ([crun(F, 10), crun(F, 20)], CRIT),
        ([crun(CanaryOutcome.SKIPPED, 5), crun(F, 10), crun(F, 20)], CRIT),
        ([crun(W)], WARN),
        ([crun(F, 10), crun(P, 20)], WARN),
        ([crun(CanaryOutcome.BLOCKED, 5), crun(P, 10)], WARN),
        ([crun(CanaryOutcome.ERROR, 5), crun(P, 10)], WARN),
        ([crun(CanaryOutcome.SKIPPED, 5), crun(P, 10)], OK),
        ([crun(P, 3 * 21_600 + 1)], WARN),
        ([crun(CanaryOutcome.SKIPPED)], OK),
        ([crun(CanaryOutcome.SKIPPED, 10), crun(CanaryOutcome.SKIPPED, 3 * 21_600 + 1)], WARN),
    ],
)
def test_health_levels_canary(runs: list[CanaryRun], level: HealthLevel) -> None:
    assert canary_mode_health(CanaryMode.FAST, runs, T0, S).level is level


@pytest.mark.parametrize(
    ("runs", "started_ago", "level"),
    [
        ([], None, OK),
        ([], 600, OK),
        ([], 3 * 21_600, OK),
        ([], 3 * 21_600 + 1, WARN),
        ([crun(CanaryOutcome.SKIPPED, 60)], 3 * 21_600 + 1, WARN),
        ([crun(CanaryOutcome.SKIPPED, 60)], 600, OK),
    ],
)
def test_canary_never_completed_waits_three_intervals(
    runs: list[CanaryRun], started_ago: float | None, level: HealthLevel
) -> None:
    since = None if started_ago is None else ago(started_ago)
    assert canary_mode_health(CanaryMode.FAST, runs, T0, S, since).level is level


@pytest.mark.parametrize(
    ("samples", "runs", "level"),
    [
        ([sample()], [], OK),
        ([sample(places=10, fill={"name": 0})], [], OK),
        ([sample(format_changed=True, at=100)], [], CRIT),
        ([sample(format_changed=True, at=100)], [crun(P, at=50)], OK),
        ([sample(format_changed=True, at=100)], [crun(W, at=50)], CRIT),
        ([sample(fill={**FULL, "location": 20})], [], CRIT),
        ([sample(fill={**FULL, "address.full": 40})], [], WARN),
        ([sample(fallback_hits={"rating": 11})], [], WARN),
        ([sample(fallback_hits={"rating": 10})], [], OK),
    ],
)
def test_health_levels_parser(
    samples: list[DriftSample], runs: list[CanaryRun], level: HealthLevel
) -> None:
    assert parser_health(samples, runs, S).level is level


def breaker(target: str, state: BreakerState, at: float = 0.0) -> BreakerRecord:
    fields: dict[str, object] = {"target": target, "state": state, "updated_at": ago(at)}
    if state is BreakerState.OPEN:
        fields |= {"opened_at": ago(10), "open_until": T0 + timedelta(seconds=50)}
        fields["last_cause"] = FailureCause.CAPTCHA
    return BreakerRecord.model_validate(fields)


def test_health_levels_breakers() -> None:
    quiet = breakers_health([], T0)
    assert quiet.level is OK
    assert [v.target for v in quiet.targets] == ["google.search", "google.detail", "nominatim"]
    assert all(v.state is BreakerState.CLOSED for v in quiet.targets)
    google = breakers_health([breaker("google.detail", BreakerState.HALF_OPEN)], T0)
    assert google.level is WARN
    opened = breakers_health([breaker("google.search", BreakerState.OPEN)], T0)
    assert opened.targets[0].retry_after_s == 50
    sites = [breaker(f"site:s{i}.example", BreakerState.OPEN, at=i) for i in range(25)]
    sites_view = breakers_health([*sites, breaker("nominatim", BreakerState.OPEN)], T0)
    assert sites_view.level is OK
    assert sites_view.sites_open == 25
    assert len(sites_view.sites_recent) == 20
    assert sites_view.sites_recent[0].target == "site:s0.example"


def test_health_levels_worker_queue_blocks() -> None:
    assert worker_health(None, T0).level is CRIT
    assert worker_health(T0 - timedelta(seconds=121), T0).level is CRIT
    assert worker_health(T0 - timedelta(seconds=30), T0).level is OK
    assert queue_health(QueueStats(), job_slots=1, aux_slots=2).level is OK
    assert queue_health(QueueStats(dead_24h=1), job_slots=1, aux_slots=2).level is WARN
    events = [
        BlockEvent(target="google.search", kind=BlockKind.CAPTCHA, observed_at=ago(a))
        for a in (7200, 60, 90_000)
    ]
    view = blocks_health(events, T0)
    assert (view.level, view.last_1h, view.last_24h) == (WARN, 1, 2)
    assert view.recent[0].observed_at == ago(60)
    assert blocks_health(events[:1], T0).level is OK


@pytest.mark.parametrize(
    ("ready", "running", "level"),
    [
        ({"run_job": 1}, {}, WARN),  # job pool idle while a job waits
        ({"run_job": 1}, {"run_job": 1}, OK),  # job pool full: waiting is expected
        ({"run_job": 1}, {"run_job": 1, "run_export": 1}, OK),
        ({"run_export": 1}, {"run_job": 1}, WARN),  # aux pool has free slots
        ({"run_export": 1}, {"run_export": 1, "run_canary": 1}, OK),  # aux pool full
        ({"run_export": 1, "run_job": 1}, {"run_job": 1, "run_export": 1}, WARN),
    ],
)
def test_queue_free_slot_is_per_pool(
    ready: dict[str, int], running: dict[str, int], level: HealthLevel
) -> None:
    stats = QueueStats(ready=ready, running=running, oldest_ready_age_s=301.0)
    assert queue_health(stats, job_slots=1, aux_slots=2).level is level
    fresh = QueueStats(ready=ready, running=running, oldest_ready_age_s=300.0)
    assert queue_health(fresh, job_slots=1, aux_slots=2).level is OK


class StubQueue:
    def __init__(self, stats: QueueStats) -> None:
        self._stats = stats

    async def enqueue(
        self,
        task: str,
        payload: Mapping[str, JsonValue],
        *,
        dedup_key: str | None = None,
        delay_s: float | None = None,
    ) -> None:
        raise AssertionError((task, payload, dedup_key, delay_s))  # pragma: no cover

    async def stats(self) -> QueueStats:
        return self._stats


async def ping_ok() -> None:
    return None


async def ping_down() -> None:
    msg = "connection refused"
    raise StorageError(msg)


async def test_snapshot_worst_component() -> None:
    health = InMemoryHealthRepo()
    await health.touch_worker("w1", T0)
    await health.add_canary_run(crun(P, mode=CanaryMode.FAST))
    await health.add_canary_run(crun(P, mode=CanaryMode.BROWSER))
    service = HealthService(health, StubQueue(QueueStats()), FakeClock(), S, ping_ok)
    snap = await service.snapshot()
    assert snap.status is OK
    assert snap.database.reachable
    assert snap.database.latency_ms == 0
    await health.add_block_event(
        BlockEvent(target="google.search", kind=BlockKind.HTTP_429, observed_at=T0)
    )
    assert (await service.snapshot()).status is WARN
    down = HealthService(health, StubQueue(QueueStats()), FakeClock(), S, ping_down)
    snap = await down.snapshot()
    assert snap.status is CRIT
    assert snap.database.error == "StorageError"
    assert "refused" not in snap.model_dump_json()


async def test_snapshot_canary_disabled_counts_as_ok() -> None:
    health = InMemoryHealthRepo()
    await health.touch_worker("w1", T0)
    settings = Settings(canary_enabled=False)
    service = HealthService(health, StubQueue(QueueStats()), FakeClock(), settings, ping_ok)
    snap = await service.snapshot()
    assert snap.canary.level is HealthLevel.DISABLED
    assert snap.status is OK


async def test_snapshot_canary_never_run_uses_worker_start() -> None:
    health = InMemoryHealthRepo()
    await health.touch_worker("w1", T0)
    queue = StubQueue(QueueStats())
    fresh = HealthService(health, queue, FakeClock(), S, ping_ok, worker_started_at=ago(600))
    assert (await fresh.snapshot()).status is OK
    old = HealthService(health, queue, FakeClock(), S, ping_ok, worker_started_at=ago(90_000))
    snap = await old.snapshot()
    assert snap.canary.level is WARN
    assert snap.status is WARN
