import uuid
from datetime import timedelta

import pytest

from leadatlas.domain import (
    BlockEvent,
    BlockKind,
    BreakerRecord,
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
    JobId,
    LeadFilter,
    LeadScore,
    NotFound,
    PageRequest,
    ScoreProfile,
    SweepResult,
    UserId,
)
from tests.fakes import (
    FakeClock,
    FakeMaintenanceRepo,
    InMemoryExportRepo,
    InMemoryGeocodeCache,
    InMemoryHealthRepo,
    InMemoryScoreProfileRepo,
    InMemoryScoreRepo,
    PurgeCall,
)
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_area

LATER = DEFAULT_START + timedelta(hours=1)


async def test_score_repos() -> None:
    scores = InMemoryScoreRepo()
    biz = BusinessId(uuid.UUID(int=1))
    await scores.save_many([(biz, LeadScore(total=10, profile="default", parts=()))])
    await scores.save_many([(biz, LeadScore(total=20, profile="default", parts=()))])
    assert scores.scores[(biz, "default")].total == 20
    profile = ScoreProfile(name="mine", label="Mine", weights={"phone": 100})
    profiles = InMemoryScoreProfileRepo([profile])
    await profiles.save(profile.model_copy(update={"name": "alpha"}))
    assert [p.name for p in await profiles.list()] == ["alpha", "mine"]
    await profiles.delete("mine")
    with pytest.raises(NotFound):
        await profiles.delete("mine")


async def test_geocode_cache_ttl() -> None:
    clock = FakeClock()
    cache = InMemoryGeocodeCache(clock)
    await cache.put("city|v1|dhaka|BD", make_area())
    assert await cache.get("city|v1|dhaka|BD", 60) == make_area()
    clock.advance(61)
    assert await cache.get("city|v1|dhaka|BD", 60) is None
    assert await cache.get("missing", 60) is None


async def test_health_repo() -> None:
    repo = InMemoryHealthRepo()
    await repo.save_breaker(BreakerRecord(target="site:a.example", updated_at=DEFAULT_START))
    await repo.save_breaker(BreakerRecord(target="google.search", updated_at=LATER))
    assert [r.target for r in await repo.list_breakers()] == ["google.search", "site:a.example"]
    assert await repo.delete_breakers_idle_since(LATER) == 1
    assert await repo.load_breaker("site:a.example") is None
    for i, start in enumerate((DEFAULT_START, LATER)):
        await repo.add_canary_run(
            CanaryRun(
                id=uuid.UUID(int=i),
                mode=CanaryMode.FAST,
                started_at=start,
                outcome=CanaryOutcome.PASS,
                next_due_at=LATER,
            )
        )
    runs = await repo.last_canary_runs(CanaryMode.FAST, 1)
    assert [r.started_at for r in runs] == [LATER]
    assert await repo.last_canary_runs(CanaryMode.BROWSER, 5) == ()
    sample = DriftSample(id=uuid.UUID(int=5), source=DriftSource.JOB, recorded_at=LATER)
    await repo.add_drift_sample(sample)
    assert await repo.drift_samples_since(LATER) == (sample,)
    old = BlockEvent(target="google.search", kind=BlockKind.HTTP_429, observed_at=DEFAULT_START)
    new = old.model_copy(update={"observed_at": LATER})
    await repo.add_block_event(old)
    await repo.add_block_event(new)
    assert await repo.recent_block_events(1) == (new,)
    assert await repo.last_worker_seen() is None
    await repo.touch_worker("w1", LATER)
    assert await repo.last_worker_seen() == LATER


async def test_export_repo_lifecycle() -> None:
    clock = FakeClock()
    repo = InMemoryExportRepo(clock)
    user = UserId(uuid.UUID(int=7))
    export = await repo.create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, user)
    assert export.status is ExportStatus.PENDING
    assert await repo.count_active(user) == 1
    await repo.set_running(export.id)
    clock.advance(10)
    assert [e.id for e in await repo.list_stale_running(clock.now())] == [export.id]
    await repo.set_ready(
        export.id, row_count=3, size_bytes=10, sha256="0" * 64, path="a.csv", expires_at=LATER
    )
    ready = await repo.get(export.id)
    assert ready is not None
    assert ready.status is ExportStatus.READY
    assert await repo.count_active(user) == 0
    other = await repo.create(LeadFilter(), ExportFormat.JSON, ExportProfile.COMPACT, None)
    await repo.set_failed(other.id, "disk: no space")
    page = await repo.list(PageRequest(limit=1))
    assert len(page.items) == 1
    with pytest.raises(NotFound):
        await repo.set_running(ExportId(uuid.UUID(int=99)))


async def test_maintenance_repo_records() -> None:
    repo = FakeMaintenanceRepo(SweepResult(expired_export_paths=("x.csv",)))
    assert await repo.purge_business(BusinessId(uuid.UUID(int=1)))
    assert await repo.purge_job(JobId(uuid.UUID(int=2)), delete_businesses=True) == 0
    assert await repo.forget_email("a@b.example", suppress=True) == 0
    assert await repo.reencrypt_secrets() == 0
    assert (await repo.sweep(LATER)).expired_export_paths == ("x.csv",)
    assert repo.sweeps == [LATER]
    assert repo.calls[1] == PurgeCall("purge_job", JobId(uuid.UUID(int=2)), flag=True)
