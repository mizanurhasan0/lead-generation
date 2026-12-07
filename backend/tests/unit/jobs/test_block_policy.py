"""Guarded calls and rule W (06 A5.1)."""

from datetime import timedelta

from leadatlas.domain import BreakerDecision, BreakerState, JobSignalType, StopReason
from leadatlas.jobs.block_policy import Guard, guarded_call, wait_allowed
from leadatlas.jobs.context import ResultBudget, RunContext, StopController
from leadatlas.jobs.progress import ProgressTracker
from tests.fakes import FakeCircuitBreaker
from tests.fakes.factories import make_job
from tests.integration.pipeline.harness import Harness
from tests.integration.pipeline.simclock import SimClock

DENY = BreakerDecision(allowed=False, state=BreakerState.OPEN, retry_after_s=100.0)
DENY_NONE = BreakerDecision(allowed=False, state=BreakerState.HALF_OPEN, retry_after_s=None)


def context(h: Harness, deadline_s: float = 3600) -> RunContext:
    job = make_job()
    tracker = ProgressTracker(job.id, h.deps.jobs, h.deps.signals, h.clock, 1.0, job.progress)
    return RunContext(
        job=job,
        spec=job.spec,
        deadline_at=h.clock.now() + timedelta(seconds=deadline_s),
        stop=StopController(h.clock),
        progress=tracker,
        budget=ResultBudget(None),
    )


async def call_ok() -> str:
    return "sent"


async def test_rule_w(sim: SimClock) -> None:
    h = Harness.build(sim)
    ctx = context(h, deadline_s=1000)
    assert wait_allowed(h.deps, ctx, 600)
    assert not wait_allowed(h.deps, ctx, 601)  # longer than block_max_wait_s
    ctx.deadline_at = sim.now() + timedelta(seconds=100)
    assert not wait_allowed(h.deps, ctx, 100)  # would end at the deadline


async def test_guarded_call_waits_then_sends(sim: SimClock) -> None:
    breaker = FakeCircuitBreaker()
    breaker.script("google.search", DENY, DENY_NONE)
    h = Harness.build(sim, breaker=breaker)
    ctx = context(h)
    gate = h.deps.gates.google_search
    result = await guarded_call(h.deps, ctx, target="google.search", gate=gate, call=call_ok)
    assert result == "sent"
    assert sim.elapsed() == 100 + 5  # retry_after, then the half-open retry
    blocks = [s for s in h.signals.published if s.type is JobSignalType.BLOCK]
    assert [b.data["waiting"] for b in blocks] == [True, True]


async def test_guarded_call_refused_and_stopped(sim: SimClock) -> None:
    breaker = FakeCircuitBreaker(default=DENY)
    h = Harness.build(sim, breaker=breaker)
    ctx = context(h, deadline_s=50)
    gate = h.deps.gates.google_search
    refused = await guarded_call(h.deps, ctx, target="google.search", gate=gate, call=call_ok)
    assert refused is Guard.REFUSED
    ctx = context(h)
    ctx.stop.request(StopReason.MAX_DURATION, scope="job")
    stopped = await guarded_call(h.deps, ctx, target="google.search", gate=gate, call=call_ok)
    assert stopped is Guard.STOPPED
    assert h.deps.limiter.acquired == []  # type: ignore[attr-defined]  # FakeRateLimiter
