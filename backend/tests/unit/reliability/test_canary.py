"""Canary runner pass, warn, fail, block, error and skip paths (06 B5.1)."""

import asyncio
import uuid
from datetime import timedelta

from structlog.testing import capture_logs

from leadatlas.domain import (
    BlockKind,
    BreakerDecision,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    DetailResult,
    DriftSource,
    FailureCause,
    FormatChanged,
    Place,
    Settings,
    Weekday,
)
from leadatlas.reliability import CanaryRunner
from tests.fakes import DEFAULT_START, FakeDetailEnricher
from tests.fakes.factories import make_block
from tests.unit.reliability.canary_support import (
    HangingCollector,
    RaisingCollector,
    RaisingDetail,
    Rig,
    good_result,
    running_job,
)

DENY = BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=100.0)


async def test_fast_pass_runs_search_and_detail_probe() -> None:
    hours = {Weekday.MONDAY: ("9 AM-5 PM",)}
    rig = Rig(detail=FakeDetailEnricher({"pid:ChIJ0": {"hours": hours}}))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.PASS
    assert run.reasons == ()
    assert run.places == 12
    assert run.fill_rates["location"] == 1.0
    assert rig.limiter.acquired == ["google.search", "google.detail"]
    assert rig.breaker.allow_calls == ["google.search", "google.detail"]
    assert rig.breaker.successes == ["google.search", "google.detail"]
    assert rig.health.canary_runs == [run]
    assert run.id == uuid.UUID(int=1)
    (sample,) = rig.health.drift_samples
    assert sample.source is DriftSource.CANARY
    assert sample.ref_id == str(run.id)
    assert sample.id == uuid.UUID(int=2)
    assert sample.fill["name"] == 12
    query = rig.search.queries[0]  # type: ignore[attr-defined]  # ScriptedCollector records queries
    assert (query.keyword, query.cell.id, query.max_results, query.country_code) == (
        "cafe",
        "canary",
        20,
        "US",
    )


async def test_browser_mode_uses_detailed_collector_and_no_probe() -> None:
    rig = Rig()
    run = await CanaryRunner(rig.deps).run(CanaryMode.BROWSER)
    assert run is not None
    assert run.outcome is CanaryOutcome.PASS
    assert len(rig.browser.queries) == 1
    assert rig.limiter.acquired == ["google.search"]


async def test_empty_detail_is_informational() -> None:
    rig = Rig()
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.PASS
    assert run.reasons == ("detail:empty",)


async def test_canary_pass_warn_fail() -> None:
    rig = Rig(good_result(5))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.FAIL
    assert "places:5<10" in run.reasons


async def test_detail_block_warns_and_records_failure() -> None:
    block = make_block(BlockKind.CAPTCHA, target="google.detail")
    rig = Rig(detail=FakeDetailEnricher(block=block))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.WARN
    assert run.reasons == ("detail:blocked:captcha",)
    assert rig.breaker.failures == [("google.detail", FailureCause.CAPTCHA)]
    assert rig.health.block_events[0].target == "google.detail"


async def test_detail_exception_warns() -> None:
    rig = Rig(detail=RaisingDetail(ValueError("boom")))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.WARN
    assert run.reasons == ("detail:error:ValueError",)


async def test_detail_breaker_open_is_informational() -> None:
    rig = Rig()
    rig.breaker.script("google.detail", DENY)
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.PASS
    assert run.reasons == ("detail:breaker_open",)
    assert rig.limiter.acquired == ["google.search"]


async def test_search_block_outcome_blocked() -> None:
    block = make_block(BlockKind.UNUSUAL_TRAFFIC)
    rig = Rig(good_result(3, block=block))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.BLOCKED
    assert run.block_kind is BlockKind.UNUSUAL_TRAFFIC
    assert run.places == 3
    assert rig.breaker.failures == [("google.search", FailureCause.UNUSUAL_TRAFFIC)]
    assert rig.breaker.successes == []
    assert len(rig.health.block_events) == 1
    assert run.next_due_at == run.started_at + timedelta(seconds=21_600 / 4)
    assert rig.limiter.count("google.detail") == 0


async def test_format_changed_fails() -> None:
    rig = Rig(collector=RaisingCollector(FormatChanged("payload")))
    with capture_logs() as logs:
        run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.FAIL
    assert run.format_changed
    assert rig.health.drift_samples[0].format_changed
    assert logs[-1]["log_level"] == "error"


async def test_timeout_is_error_and_cancels_collect() -> None:
    hanging = HangingCollector()
    rig = Rig(collector=hanging)
    task = asyncio.create_task(CanaryRunner(rig.deps).run(CanaryMode.FAST))
    await rig.clock.run_until_done(task)
    run = task.result()
    assert run is not None
    assert run.outcome is CanaryOutcome.ERROR
    assert run.reasons == ("timeout",)
    assert run.duration_ms == 60_000
    assert hanging.cancelled


async def test_other_exception_is_error() -> None:
    rig = Rig(collector=RaisingCollector(RuntimeError()))
    run = await CanaryRunner(rig.deps).run(CanaryMode.FAST)
    assert run is not None
    assert run.outcome is CanaryOutcome.ERROR
    assert run.reasons == ("error:RuntimeError",)


async def test_canary_skips_when_breaker_open_or_busy() -> None:
    busy = Rig(jobs=[running_job()])
    run = await CanaryRunner(busy.deps).run(CanaryMode.FAST)
    assert run is not None
    assert (run.outcome, run.reasons) == (CanaryOutcome.SKIPPED, ("busy",))
    assert busy.health.drift_samples == []
    assert busy.breaker.allow_calls == []

    blocked = Rig()
    blocked.breaker.script("google.search", DENY)
    run = await CanaryRunner(blocked.deps).run(CanaryMode.FAST)
    assert run is not None
    assert (run.outcome, run.reasons) == (CanaryOutcome.SKIPPED, ("breaker_open",))
    for rig in (busy, blocked):
        assert rig.search.queries == []  # type: ignore[attr-defined]  # ScriptedCollector
        assert rig.limiter.acquired == []


async def test_disabled_and_recent_runs_are_noops() -> None:
    disabled = Rig(settings=Settings(canary_enabled=False))
    assert await CanaryRunner(disabled.deps).run(CanaryMode.FAST) is None
    rig = Rig()
    runner = CanaryRunner(rig.deps)
    assert await runner.run(CanaryMode.FAST) is not None
    await rig.clock.advance(59)
    assert await runner.run(CanaryMode.FAST) is None
    assert await runner.run(CanaryMode.BROWSER) is not None
    await rig.clock.advance(1)
    assert await runner.run(CanaryMode.FAST) is not None
    assert rig.clock.now() == DEFAULT_START + timedelta(seconds=60)


class HangingDetail:
    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        await asyncio.Event().wait()
        raise AssertionError((place, needed))  # pragma: no cover - never reached


async def test_detail_timeout_warns() -> None:
    rig = Rig(detail=HangingDetail())
    task = asyncio.create_task(CanaryRunner(rig.deps).run(CanaryMode.FAST))
    await rig.clock.run_until_done(task)
    run = task.result()
    assert run is not None
    assert run.outcome is CanaryOutcome.WARN
    assert run.reasons == ("detail:timeout",)
