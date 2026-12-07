"""Website, score, cache, health, export and maintenance repositories on a scripted connection."""

import uuid
from datetime import timedelta
from typing import Any

import pytest

from leadatlas.domain import (
    BlockEvent,
    BlockKind,
    BreakerRecord,
    BusinessId,
    CanaryMode,
    Conflict,
    ExportFormat,
    ExportId,
    ExportProfile,
    InvalidInput,
    JobId,
    LeadFilter,
    LeadScore,
    NotFound,
    PageRequest,
    ScoreProfile,
)
from leadatlas.storage.admin_repos import PgExportRepo
from leadatlas.storage.cache_repos import PgGeocodeCache, area_to_row
from leadatlas.storage.maintenance import PgMaintenanceRepo
from leadatlas.storage.mappers.website import state_to_values
from leadatlas.storage.reliability_repos import PgHealthRepo
from leadatlas.storage.score_repo import PgScoreProfileRepo, PgScoreRepo
from leadatlas.storage.website_repo import PgWebsiteRepo
from leadatlas.storage.website_rules import initial_state
from tests.contract.repos.builders import crawl, email, later
from tests.fakes import FakeClock
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_area
from tests.unit.storage.scripted import Result, ScriptedConn, ScriptedDatabase, when

KEY = b"k" * 32


def website_row(**overrides: object) -> dict[str, Any]:
    row = {**state_to_values(initial_state(crawl(), DEFAULT_START)), "id": uuid.UUID(int=7)}
    row.update({"inserted": True, **overrides})
    return row


async def test_website_save_and_fresh() -> None:
    conn = ScriptedConn(
        when(
            ("INSERT INTO website", Result([website_row()])),
            ("FROM website", Result([website_row()])),
        )
    )
    sites = PgWebsiteRepo(ScriptedDatabase(conn), FakeClock(), failure_ttl_s=10)
    assert await sites.save(crawl(email("a@acme.example"))) == uuid.UUID(int=7)
    assert any("INSERT INTO contact" in s and "ON CONFLICT" in s for s in conn.executed)
    assert conn.executed[-1].startswith("UPDATE website")
    fresh = await sites.get_fresh("ACME.example", 100)
    assert fresh is not None
    assert await sites.get_fresh("acme.example", 0) is None
    late = ScriptedConn(
        when(("INSERT INTO website", Result([website_row(inserted=False, crawled_at=later(99))])))
    )
    sites = PgWebsiteRepo(ScriptedDatabase(late), FakeClock(), failure_ttl_s=10)
    await sites.save(crawl())
    assert not any(s.startswith("UPDATE website") for s in late.executed)
    stale = ScriptedConn(when(("FROM website", Result([website_row(crawled_at=later(-999))]))))
    assert (
        await PgWebsiteRepo(ScriptedDatabase(stale), FakeClock(), failure_ttl_s=10).get_fresh(
            "a", 5
        )
        is None
    )
    assert (
        await PgWebsiteRepo(
            ScriptedDatabase(ScriptedConn()), FakeClock(), failure_ttl_s=1
        ).get_fresh("x", 5)
        is None
    )


async def test_scores_and_profiles() -> None:
    conn = ScriptedConn(
        when(
            (
                "FROM app_setting",
                Result([{"value": {"b": {"name": "bb", "label": "B", "weights": {}}}}]),
            )
        )
    )
    db = ScriptedDatabase(conn)
    await PgScoreRepo(db, FakeClock()).save_many([])
    score = LeadScore(total=5, profile="default", parts=())
    await PgScoreRepo(db, FakeClock()).save_many([(BusinessId(uuid.uuid4()), score)])
    assert "ON CONFLICT (business_id, profile) DO UPDATE" in conn.executed[-1]
    profiles = PgScoreProfileRepo(db, FakeClock())
    assert [p.name for p in await profiles.list()] == ["bb"]
    await profiles.save(ScoreProfile(name="mine", label="M", weights={}))
    assert "app_setting.value ||" in conn.executed[-1]
    await profiles.delete("mine")
    missing = PgScoreProfileRepo(
        ScriptedDatabase(ScriptedConn(when(("UPDATE", Result(rowcount=0))))), FakeClock()
    )
    with pytest.raises(NotFound):
        await missing.delete("mine")
    assert await PgScoreProfileRepo(ScriptedDatabase(ScriptedConn()), FakeClock()).list() == []


async def test_geocode_and_health() -> None:
    area = make_area()
    row = {**area_to_row("k", area), "fetched_at": DEFAULT_START}
    breaker = BreakerRecord(target="google.search", updated_at=DEFAULT_START)
    breaker_row = {**breaker.model_dump(), "state": "closed"}
    conn = ScriptedConn(
        when(
            ("FROM geocode_cache", Result([row])),
            ("FROM breaker_state", Result([breaker_row])),
            ("max(worker_heartbeat", Result([{"m": DEFAULT_START}])),
            (
                "FROM block_event",
                Result(
                    [
                        {
                            "target": "t",
                            "kind": "captcha",
                            "detail": None,
                            "job_id": None,
                            "observed_at": DEFAULT_START,
                        }
                    ]
                ),
            ),
        )
    )
    db = ScriptedDatabase(conn)
    cache = PgGeocodeCache(db, FakeClock())
    await cache.put("k", area)
    assert await cache.get("k", 10) == area
    health = PgHealthRepo(db, FakeClock())
    await health.save_breaker(breaker)
    assert await health.load_breaker("google.search") == breaker
    assert list(await health.list_breakers()) == [breaker]
    await health.delete_breakers_idle_since(DEFAULT_START)
    assert "greatest(breaker_state.updated_at, breaker_state.open_until) <" in conn.executed[-1]
    await health.add_block_event(
        BlockEvent(target="t", kind=BlockKind.CAPTCHA, observed_at=DEFAULT_START)
    )
    assert len(await health.recent_block_events(5)) == 1
    await health.touch_worker("w", DEFAULT_START)
    assert await health.last_worker_seen() == DEFAULT_START
    assert list(await health.last_canary_runs(CanaryMode.FAST, 3)) == []
    assert list(await health.drift_samples_since(DEFAULT_START)) == []
    empty = PgHealthRepo(ScriptedDatabase(ScriptedConn()), FakeClock())
    assert await empty.load_breaker("x") is None


def export_row(n: int) -> dict[str, Any]:
    return {
        "id": uuid.UUID(int=n), "status": "pending", "format": "csv", "profile": "full",
        "filter": LeadFilter().model_dump(mode="json"), "row_count": None, "size_bytes": None,
        "sha256": None, "path": None, "error": None, "created_by": None,
        "created_at": later(n), "finished_at": None, "expires_at": None,
    }  # fmt: skip


async def test_exports() -> None:
    conn = ScriptedConn(
        when(
            ("count(*)", Result([{"n": 2}])),
            ("export_file", Result([export_row(2), export_row(1)])),
        )
    )
    exports = PgExportRepo(ScriptedDatabase(conn), FakeClock(), KEY, count_cap=10)
    assert (await exports.get(ExportId(uuid.UUID(int=2)))) is not None
    await exports.set_running(ExportId(uuid.UUID(int=2)))
    await exports.set_ready(
        ExportId(uuid.UUID(int=2)),
        row_count=1,
        size_bytes=2,
        sha256="a" * 64,
        path="x.csv",
        expires_at=later(9),
    )
    await exports.set_failed(ExportId(uuid.UUID(int=2)), "e" * 2000)
    assert len(conn.params[-1]["error"]) == 1000
    page = await exports.list(PageRequest(limit=1))
    assert page.next_cursor is not None
    assert await exports.count_active(None) == 2
    assert len(await exports.list_stale_running(later(5))) == 2
    one = ScriptedConn(when(("INSERT INTO export_file", Result([export_row(1)]))))
    created_export = await PgExportRepo(
        ScriptedDatabase(one), FakeClock(), KEY, count_cap=10
    ).create(LeadFilter(), ExportFormat.CSV, ExportProfile.FULL, None)
    assert created_export.id == uuid.UUID(int=1)
    missing = PgExportRepo(
        ScriptedDatabase(ScriptedConn(when(("UPDATE", Result(rowcount=0))))),
        FakeClock(),
        KEY,
        count_cap=1,
    )
    with pytest.raises(NotFound):
        await missing.set_running(ExportId(uuid.uuid4()))


def _file() -> dict[str, Any]:
    return {
        "row_count": 1,
        "size_bytes": 2,
        "sha256": "a" * 64,
        "path": "x.csv",
        "expires_at": later(9),
    }


async def test_export_status_writes_are_conditional() -> None:
    """Each write updates only rows whose status it may change and says whether it did (F2)."""
    changed = ScriptedConn()  # default answer: one row affected
    export_id = ExportId(uuid.UUID(int=4))
    exports = PgExportRepo(ScriptedDatabase(changed), FakeClock(), KEY, count_cap=1)
    assert await exports.set_running(export_id) is True
    assert await exports.set_ready(export_id, **_file()) is True
    assert await exports.set_failed(export_id, "disk full") is True
    updates = [s for s in changed.executed if s.startswith("UPDATE export_file")]
    assert len(updates) == 3
    assert all("export_file.id = " in s and "export_file.status IN (" in s for s in updates)
    allowed = [params["status_1"] for params in changed.params]  # the status list of the IN
    assert allowed == [
        ["pending", "running"],
        ["pending", "running", "failed"],
        ["pending", "running"],
    ]
    assert changed.params[1]["error"] is None  # a ready export carries no earlier failure text

    final = ScriptedConn(
        when(
            ("UPDATE export_file", Result(rowcount=0)),
            ("SELECT export_file.id", Result([{"id": export_id}])),
        )
    )
    repo = PgExportRepo(ScriptedDatabase(final), FakeClock(), KEY, count_cap=1)
    assert await repo.set_running(export_id) is False
    assert await repo.set_ready(export_id, **_file()) is False
    assert await repo.set_failed(export_id, "late failure") is False
    writes = [s for s in final.executed if s.startswith(("UPDATE", "SELECT"))]
    assert len(writes) == 6  # one refused update, then one lookup, per write

    unknown = PgExportRepo(
        ScriptedDatabase(ScriptedConn(when(("UPDATE", Result(rowcount=0))))),
        FakeClock(),
        KEY,
        count_cap=1,
    )
    with pytest.raises(NotFound):
        await unknown.set_ready(export_id, **_file())
    with pytest.raises(NotFound):
        await unknown.set_failed(export_id, "late failure")


async def test_maintenance() -> None:
    conn = ScriptedConn(
        when(
            ("SELECT job.status", Result([{"s": "completed"}])),
            ("DELETE FROM business", Result([{"d": "acme.example"}])),
            ("SELECT job_result.business_id", Result([{"b": uuid.UUID(int=1)}])),
            ("DELETE FROM contact", Result([{"w": uuid.UUID(int=7)}])),
            ("DELETE FROM export_file", Result([{"p": "a.csv"}, {"p": None}])),
        )
    )
    maintenance = PgMaintenanceRepo(
        ScriptedDatabase(conn), contact_retention_days=90, geocode_ttl_s=60
    )
    assert await maintenance.purge_business(BusinessId(uuid.uuid4()))
    assert any("DELETE FROM website" in s for s in conn.executed)
    assert await maintenance.purge_job(JobId(uuid.uuid4()), delete_businesses=True) == 1
    assert await maintenance.forget_email("A@Acme.Example ", suppress=False) == 1
    assert conn.params[-2]["value_1"] == "a@acme.example"
    with pytest.raises(InvalidInput):
        await maintenance.forget_email("a@acme.example", suppress=True)
    result = await maintenance.sweep(DEFAULT_START + timedelta(days=1))
    assert result.expired_export_paths == ("a.csv",)
    assert set(result.counts) == {"exports", "breakers", "contacts", "geocode", "block_events"}
    assert await maintenance.reencrypt_secrets() == 0
    running = ScriptedConn(when(("SELECT job.status", Result([{"s": "running"}]))))
    with pytest.raises(Conflict):
        await PgMaintenanceRepo(
            ScriptedDatabase(running), contact_retention_days=1, geocode_ttl_s=1
        ).purge_job(JobId(uuid.uuid4()), delete_businesses=False)
    with pytest.raises(NotFound):
        await PgMaintenanceRepo(
            ScriptedDatabase(ScriptedConn()), contact_retention_days=1, geocode_ttl_s=1
        ).purge_job(JobId(uuid.uuid4()), delete_businesses=False)
