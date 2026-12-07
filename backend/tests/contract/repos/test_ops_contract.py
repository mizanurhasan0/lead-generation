"""Contract of the small ports: score profiles, geocode cache, health, exports (05 §7)."""

import uuid
from datetime import timedelta

import pytest

from leadatlas.domain import (
    BlockEvent,
    BlockKind,
    BreakerRecord,
    BreakerState,
    BusinessId,
    CanaryMode,
    CanaryOutcome,
    CanaryRun,
    DriftSample,
    DriftSource,
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportStatus,
    FailureCause,
    LeadFilter,
    LeadScore,
    NotFound,
    PageRequest,
    ScoreProfile,
    UserId,
)
from tests.contract.repos.builders import later
from tests.contract.repos.conftest import Harness
from tests.fakes.factories import make_area

HOUR = timedelta(hours=1)


async def test_score_profiles(harness: Harness) -> None:
    repo = harness.repos.score_profiles
    assert list(await repo.list()) == []
    mine = ScoreProfile(name="mine", label="Mine", weights={"has_email": 40})
    await repo.save(mine)
    await repo.save(ScoreProfile(name="alpha", label="Alpha", weights={}))
    await repo.save(mine.model_copy(update={"label": "Mine v2"}))
    assert [(p.name, p.label) for p in await repo.list()] == [
        ("alpha", "Alpha"),
        ("mine", "Mine v2"),
    ]
    await repo.delete("mine")
    with pytest.raises(NotFound):
        await repo.delete("mine")
    assert [p.name for p in await repo.list()] == ["alpha"]


async def test_scores_need_a_business(harness: Harness) -> None:
    with pytest.raises(NotFound):
        await harness.repos.scores.save_many(
            [(BusinessId(uuid.uuid4()), LeadScore(total=1, profile="default", parts=()))]
        )


async def test_geocode_cache(harness: Harness) -> None:
    cache = harness.repos.geocode_cache
    area = make_area(radius_m=5000)
    await cache.put("city|dhaka|BD", area)
    harness.clock.advance(100)
    assert await cache.get("city|dhaka|BD", 100) == area
    assert await cache.get("city|dhaka|BD", 99) is None
    assert await cache.get("missing", 100) is None
    await cache.put("city|dhaka|BD", make_area(name="Dhaka 2"))
    got = await cache.get("city|dhaka|BD", 0)
    assert got is not None
    assert got.name == "Dhaka 2"


async def test_breakers(harness: Harness) -> None:
    health = harness.repos.health
    now = harness.clock.now()
    closed = BreakerRecord(target="site:a.example", updated_at=now - 2 * HOUR)
    cooling = BreakerRecord(
        target="google.search",
        state=BreakerState.OPEN,
        consecutive_failures=2,
        multiplier=2,
        last_cause=FailureCause.CAPTCHA,
        opened_at=now - 2 * HOUR,
        open_until=now + HOUR,
        updated_at=now - 2 * HOUR,
    )
    expired = cooling.model_copy(update={"target": "google.detail", "open_until": now - HOUR})
    for record in (closed, cooling, expired):
        await health.save_breaker(record)
    assert await health.load_breaker("google.search") == cooling
    assert await health.load_breaker("nope") is None
    # an OPEN row whose cooldown is still running survives the idle sweep (lead decision)
    assert await health.delete_breakers_idle_since(now - HOUR / 2) == 2
    assert [b.target for b in await health.list_breakers()] == ["google.search"]
    await health.save_breaker(cooling.model_copy(update={"state": BreakerState.CLOSED}))
    stored = await health.load_breaker("google.search")
    assert stored is not None
    assert stored.state is BreakerState.CLOSED


async def test_canary_drift_blocks_heartbeats(harness: Harness) -> None:
    health = harness.repos.health
    now = harness.clock.now()
    runs = [
        CanaryRun(
            id=uuid.UUID(int=i + 1),
            mode=CanaryMode.FAST,
            started_at=later(i),
            outcome=CanaryOutcome.PASS,
            reasons=("ok",),
            fill_rates={"name": 1.0},
            next_due_at=later(3600),
        )
        for i in range(3)
    ]
    for run in runs:
        await health.add_canary_run(run)
    assert list(await health.last_canary_runs(CanaryMode.FAST, 2)) == [runs[2], runs[1]]
    assert list(await health.last_canary_runs(CanaryMode.BROWSER, 2)) == []
    sample = DriftSample(
        id=uuid.uuid4(), source=DriftSource.JOB, recorded_at=later(10), fill={"name": 3}
    )
    await health.add_drift_sample(sample)
    assert list(await health.drift_samples_since(later(10))) == [sample]
    assert list(await health.drift_samples_since(later(11))) == []
    events = [
        BlockEvent(target="google.search", kind=BlockKind.CAPTCHA, observed_at=later(i))
        for i in range(3)
    ]
    for event in events:
        await health.add_block_event(event)
    assert list(await health.recent_block_events(2)) == [events[2], events[1]]
    assert await health.last_worker_seen() is None
    await health.touch_worker("w1", now)
    await health.touch_worker("w2", later(30))
    await health.touch_worker("w1", later(10))
    assert await health.last_worker_seen() == later(30)


async def test_exports(harness: Harness) -> None:
    repo = harness.repos.exports
    user = UserId(uuid.uuid4())
    flt = LeadFilter(country="BD", has_email=True)
    first = await repo.create(flt, ExportFormat.CSV, ExportProfile.FULL, user)
    assert (first.status, first.filter, first.created_by) == (ExportStatus.PENDING, flt, user)
    harness.clock.advance(1)
    second = await repo.create(LeadFilter(), ExportFormat.XLSX, ExportProfile.COMPACT, None)
    await repo.set_running(first.id)
    assert await repo.count_active(user) == 1
    assert await repo.count_active(None) == 1
    assert [e.id for e in await repo.list_stale_running(later(5))] == [first.id]
    await repo.set_ready(
        first.id,
        row_count=3,
        size_bytes=99,
        sha256="a" * 64,
        path="exports/x.csv",
        expires_at=later(60),
    )
    await repo.set_failed(second.id, "disk full")
    ready = await repo.get(first.id)
    assert ready is not None
    assert (ready.status, ready.row_count, ready.path) == (ExportStatus.READY, 3, "exports/x.csv")
    assert await repo.count_active(user) == 0
    with pytest.raises(NotFound):
        await repo.set_running(ExportId(uuid.uuid4()))
    assert await repo.get(ExportId(uuid.uuid4())) is None
    page = await repo.list(PageRequest(limit=1))
    assert [e.id for e in page.items] == [second.id]
    assert page.next_cursor is not None
    rest = await repo.list(PageRequest(limit=1, cursor=page.next_cursor))
    assert [e.id for e in rest.items] == [first.id]
    assert rest.next_cursor is None
