"""Canary schedule: next-due rules, start delay and restart survival (06 B5.2)."""

import uuid
from datetime import datetime, timedelta

from leadatlas.domain import CanaryMode, CanaryOutcome, CanaryRun, Settings
from leadatlas.reliability import CanaryScheduler
from leadatlas.reliability.canary_schedule import canary_query, next_due_at
from tests.fakes import DEFAULT_START, FakeClock, FakeRng, FakeTaskQueue, InMemoryHealthRepo

SETTINGS = Settings()
T0 = DEFAULT_START


def run(outcome: CanaryOutcome, at: float = 0.0, mode: CanaryMode = CanaryMode.FAST) -> CanaryRun:
    started = T0 + timedelta(seconds=at)
    return CanaryRun(
        id=uuid.uuid4(), mode=mode, started_at=started, outcome=outcome, next_due_at=started
    )


def due(outcome: CanaryOutcome, previous: list[CanaryRun], jitter: float = 0.05) -> datetime:
    rng = FakeRng.scripted(uniform=[jitter])
    return next_due_at(
        SETTINGS, rng, mode=CanaryMode.FAST, started_at=T0, outcome=outcome, previous=previous
    )


def test_canary_schedule_next_due_normal() -> None:
    assert due(CanaryOutcome.PASS, []) == T0 + timedelta(seconds=21_600 * 1.05)
    assert due(CanaryOutcome.WARN, [], jitter=-0.1) == T0 + timedelta(seconds=21_600 * 0.9)
    browser = next_due_at(
        SETTINGS,
        FakeRng.scripted(uniform=[0.0]),
        mode=CanaryMode.BROWSER,
        started_at=T0,
        outcome=CanaryOutcome.PASS,
        previous=[],
    )
    assert browser == T0 + timedelta(seconds=86_400)


def test_canary_schedule_fail_confirm() -> None:
    assert due(CanaryOutcome.FAIL, [run(CanaryOutcome.PASS)]) == T0 + timedelta(seconds=900)
    confirmed = [run(CanaryOutcome.SKIPPED), run(CanaryOutcome.FAIL)]
    assert due(CanaryOutcome.FAIL, confirmed) == T0 + timedelta(seconds=21_600 * 1.05)


def test_canary_schedule_skipped_blocked_error() -> None:
    for outcome in (CanaryOutcome.SKIPPED, CanaryOutcome.BLOCKED, CanaryOutcome.ERROR):
        assert due(outcome, []) == T0 + timedelta(seconds=21_600 / 4)


async def test_canary_schedule_start_delay_and_restart() -> None:
    clock = FakeClock()
    health = InMemoryHealthRepo()
    queue = FakeTaskQueue()
    scheduler = CanaryScheduler(health, queue, clock, FakeRng.scripted(uniform=[120.0]), SETTINGS)
    assert scheduler.first_due_at == T0 + timedelta(seconds=120)
    assert await scheduler.due(T0 + timedelta(seconds=119)) == ()
    assert await scheduler.due(T0 + timedelta(seconds=120)) == (
        CanaryMode.FAST,
        CanaryMode.BROWSER,
    )
    assert [t.dedup_key for t in queue.enqueued] == ["run_canary:fast", "run_canary:browser"]
    assert queue.enqueued[0].payload == {"mode": "fast"}

    stored = run(CanaryOutcome.PASS, at=200).model_copy(
        update={"next_due_at": T0 + timedelta(seconds=5000)}
    )
    await health.add_canary_run(stored)
    restarted = CanaryScheduler(
        health, FakeTaskQueue(), clock, FakeRng.scripted(uniform=[600.0]), SETTINGS
    )
    assert await restarted.due(T0 + timedelta(seconds=4999)) == (CanaryMode.BROWSER,)
    assert await restarted.due(T0 + timedelta(seconds=5000)) == (
        CanaryMode.FAST,
        CanaryMode.BROWSER,
    )


async def test_scheduler_disabled() -> None:
    scheduler = CanaryScheduler(
        InMemoryHealthRepo(),
        FakeTaskQueue(),
        FakeClock(),
        FakeRng.scripted(uniform=[60.0]),
        Settings(canary_enabled=False),
    )
    assert await scheduler.due(T0 + timedelta(days=1)) == ()


def test_canary_query_cell() -> None:
    query = canary_query(SETTINGS)
    bbox = query.cell.bbox
    assert round(bbox.max_lat - bbox.min_lat, 6) == 0.02
    assert query.cell.zoom == 15
    assert query.cell.depth == 0
    assert query.language == "en"
