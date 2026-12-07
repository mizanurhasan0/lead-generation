"""Block retry policy end to end (06 A5): waits, breaker, streaks, resume while open."""

from itertools import pairwise

from leadatlas.domain import (
    BlockKind,
    BreakerDecision,
    BreakerState,
    CellStatus,
    FailureCause,
    JobStatus,
    StopReason,
)
from tests.fakes import FakeCircuitBreaker
from tests.integration.pipeline.fakes import ScriptCollector, Step, blocked, clean, places_for
from tests.integration.pipeline.harness import Harness, make_settings, real_breaker, spec
from tests.integration.pipeline.simclock import SimClock


def always_blocked(clock: SimClock, kind: BlockKind) -> ScriptCollector:
    return ScriptCollector(clock, default=lambda _q: blocked(clock.now(), kind=kind))


def with_real_breaker(clock: SimClock, collector: ScriptCollector, **settings: object) -> Harness:
    h = Harness.build(clock, settings=make_settings(**settings), collector=collector)
    breaker = real_breaker(clock, h.repos, h.deps.settings)
    return Harness.build(
        clock, settings=h.deps.settings, collector=collector, repos=h.repos, breaker=breaker
    )


def relative_times(h: Harness) -> list[float]:
    first = h.collector.calls[0].at
    return [(c.at - first).total_seconds() for c in h.collector.calls]


async def test_block_at_cell_3_retries_then_recovers(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    breaker = FakeCircuitBreaker()
    h = Harness.build(sim, collector=collector, breaker=breaker)
    cell = (await h.initial_cells())[2]
    collector.script["c2"] = [
        blocked(sim.now()),
        blocked(sim.now()),
        clean(*places_for(cell, 2)),
    ]
    job = await h.run()
    times = [c.at for c in collector.calls_for("c2")]
    assert [(b - a).total_seconds() for a, b in pairwise(times)] == [30, 90]
    assert 30.0 in sim.sleeps
    assert 90.0 in sim.sleeps
    assert (await h.statuses(job.id))["c2"] is CellStatus.DONE
    assert job.status is JobStatus.COMPLETED
    assert breaker.failures == [("google.search", FailureCause.CAPTCHA)] * 2
    assert len(breaker.successes) == 9
    assert len(h.store.results) == 2


async def test_block_persists_partial_blocked(sim: SimClock) -> None:
    h = with_real_breaker(sim, always_blocked(sim, BlockKind.CAPTCHA))
    job = await h.run()
    assert relative_times(h) == [0, 30, 330, 930]
    assert [c.cell_id for c in h.collector.calls] == ["c0", "c0", "c0", "c1"]
    statuses = await h.statuses(job.id)
    assert statuses["c0"] is CellStatus.BLOCKED
    assert statuses["c1"] is CellStatus.BLOCKED
    assert [statuses[f"c{i}"] for i in range(2, 9)] == [CellStatus.PENDING] * 7
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.BLOCKED
    assert len(h.health.block_events) == 4


async def test_block_429_six_requests_then_stop(sim: SimClock) -> None:
    h = with_real_breaker(sim, always_blocked(sim, BlockKind.HTTP_429))
    job = await h.run()
    assert len(h.collector.calls) == 6
    assert relative_times(h)[-1] == 960
    assert (await h.statuses(job.id))["c2"] is CellStatus.PENDING
    assert h.collector.calls_for("c2") == []
    assert job.stop_reason is StopReason.BLOCKED


async def test_block_keeps_places(sim: SimClock) -> None:
    collector = ScriptCollector(sim)
    h = Harness.build(sim, settings=make_settings(block_retry_waits_s=()), collector=collector)
    cell = (await h.initial_cells())[0]
    collector.script["c0"] = [blocked(sim.now(), *places_for(cell, 4))]
    job = await h.run()
    assert (await h.statuses(job.id))["c0"] is CellStatus.BLOCKED
    assert job.progress.places_found == 4
    assert len(h.store.results) == 4
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.BLOCKED


async def test_three_blocked_cells_stop(sim: SimClock) -> None:
    cooldowns = {cause.value: 1 for cause in FailureCause}
    h = with_real_breaker(
        sim,
        always_blocked(sim, BlockKind.CAPTCHA),
        breaker_cooldown_s=cooldowns,
        block_retry_waits_s=(1.0, 1.0),
    )
    job = await h.run()
    statuses = await h.statuses(job.id)
    assert [statuses[f"c{i}"] for i in range(3)] == [CellStatus.BLOCKED] * 3
    assert [statuses[f"c{i}"] for i in range(3, 9)] == [CellStatus.PENDING] * 6
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.BLOCKED
    assert job.progress.cells_blocked == 3


async def test_resume_partial_blocked_collects_only_unfinished(sim: SimClock) -> None:
    cooldowns = {cause.value: 1 for cause in FailureCause}
    collector = ScriptCollector(sim)
    h = with_real_breaker(
        sim, collector, breaker_cooldown_s=cooldowns, block_retry_waits_s=(1.0, 1.0)
    )
    cells = await h.initial_cells()
    for cell in cells[:3]:
        collector.script[str(cell.id)] = [clean(*places_for(cell, 1))]
    for cell in cells[3:6]:
        steps: list[Step] = [blocked(sim.now()), blocked(sim.now()), blocked(sim.now()), clean()]
        collector.script[str(cell.id)] = steps
    job = await h.run()
    assert job.stop_reason is StopReason.BLOCKED
    calls_before = len(collector.calls)
    sim.advance(3600)
    resumed = await h.service.resume(job.id)
    assert resumed.status is JobStatus.PENDING
    await h.runner.run(job.id)
    done = await h.job(job.id)
    again = {c.cell_id for c in collector.calls[calls_before:]}
    assert again == {f"c{i}" for i in range(3, 9)}
    assert done.status is JobStatus.COMPLETED


async def test_resume_while_breaker_open_sends_nothing(sim: SimClock) -> None:
    h = with_real_breaker(sim, always_blocked(sim, BlockKind.CAPTCHA))
    job = await h.run()
    assert job.stop_reason is StopReason.BLOCKED
    sent = len(h.collector.calls)
    await h.service.resume(job.id)
    await h.runner.run(job.id)
    again = await h.job(job.id)
    assert len(h.collector.calls) == sent
    assert again.status is JobStatus.PARTIAL
    assert again.stop_reason is StopReason.BLOCKED
    statuses = await h.statuses(job.id)
    assert statuses["c0"] is CellStatus.PENDING  # BLOCKED cells were reset by resume
    assert all(s is CellStatus.PENDING for s in statuses.values())


async def test_cooldown_wait_never_crosses_deadline(sim: SimClock) -> None:
    breaker = FakeCircuitBreaker(
        default=BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=300.0)
    )
    h = Harness.build(sim, breaker=breaker)
    job = await h.run(spec(max_duration_s=200))
    assert h.collector.calls == []
    assert sim.elapsed() < 200
    assert job.status is JobStatus.PARTIAL
    assert job.stop_reason is StopReason.BLOCKED
