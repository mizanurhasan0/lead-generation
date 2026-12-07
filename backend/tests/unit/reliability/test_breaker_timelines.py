"""The worked timelines of 06 B3.5 end to end through ``PersistentCircuitBreaker``."""

from datetime import timedelta

from leadatlas.domain import BreakerDecision, BreakerState, FailureCause, Settings
from leadatlas.reliability import BreakerPolicy, PersistentCircuitBreaker
from tests.fakes import DEFAULT_START, FakeClock, InMemoryHealthRepo

POLICY = BreakerPolicy.from_settings(Settings())
SEARCH = "google.search"


class Harness:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.repo = InMemoryHealthRepo()
        self.breaker = PersistentCircuitBreaker(self.repo, self.clock, POLICY)

    def at(self, seconds: float) -> None:
        target = DEFAULT_START + timedelta(seconds=seconds)
        self.clock.advance((target - self.clock.now()).total_seconds())

    def restart(self) -> None:
        self.breaker = PersistentCircuitBreaker(self.repo, self.clock, POLICY)

    async def allow(self, t: float, target: str = SEARCH) -> BreakerDecision:
        self.at(t)
        return await self.breaker.allow(target)

    async def fail(self, t: float, cause: FailureCause, target: str = SEARCH) -> None:
        self.at(t)
        await self.breaker.record_failure(target, cause)

    async def ok(self, t: float, target: str = SEARCH) -> None:
        self.at(t)
        await self.breaker.record_success(target)

    def stored_state(self, target: str = SEARCH) -> BreakerState:
        return self.repo.breakers[target].state


def until(h: Harness, target: str = SEARCH) -> float:
    open_until = h.repo.breakers[target].open_until
    assert open_until is not None
    return (open_until - DEFAULT_START).total_seconds()


async def test_timeline_T1_captcha_that_clears() -> None:  # noqa: N802 - spec test name
    h = Harness()
    await h.fail(0, FailureCause.CAPTCHA)
    assert h.stored_state() is BreakerState.CLOSED
    await h.fail(30, FailureCause.CAPTCHA)
    assert h.stored_state() is BreakerState.OPEN
    assert until(h) == 330
    denied = await h.allow(100)
    assert not denied.allowed
    assert denied.retry_after_s == 230
    trial = await h.allow(330)
    assert trial.allowed
    assert trial.state is BreakerState.HALF_OPEN
    await h.ok(332)
    assert h.repo.breakers[SEARCH].trials_succeeded == 1
    assert (await h.allow(334)).allowed
    await h.ok(336)
    record = h.repo.breakers[SEARCH]
    assert record.state is BreakerState.CLOSED
    assert record.multiplier == 1


async def test_timeline_T2_429_never_clears_doubles_and_caps() -> None:  # noqa: N802
    h = Harness()
    await h.fail(0, FailureCause.HTTP_429)
    await h.fail(0, FailureCause.HTTP_429)
    assert until(h) == 60
    expected = [(60, 180, 2), (180, 420, 4), (420, 900, 8), (900, 1860, 16), (1860, 2820, 16)]
    for trial_at, open_until, multiplier in expected:
        assert not (await h.allow(trial_at - 1)).allowed
        assert (await h.allow(trial_at)).allowed
        await h.fail(trial_at, FailureCause.HTTP_429)
        assert until(h) == open_until
        assert h.repo.breakers[SEARCH].multiplier == multiplier


async def test_timeline_T3_success_resets_count() -> None:  # noqa: N802
    h = Harness()
    site = "site:acme.example"
    for t in range(4):
        await h.fail(t, FailureCause.TIMEOUT, site)
    await h.ok(4, site)
    assert h.repo.breakers[site].consecutive_failures == 0
    for t in range(5, 9):
        await h.fail(t, FailureCause.TIMEOUT, site)
    assert h.stored_state(site) is BreakerState.CLOSED
    await h.fail(9, FailureCause.TIMEOUT, site)
    assert h.stored_state(site) is BreakerState.OPEN
    assert until(h, site) == 9 + 15


async def test_timeline_T4_concurrent_failures_counted_once() -> None:  # noqa: N802
    h = Harness()
    detail = "google.detail"
    await h.fail(10.0, FailureCause.HTTP_429, detail)
    await h.fail(10.1, FailureCause.HTTP_429, detail)
    opened = h.repo.breakers[detail]
    assert opened.state is BreakerState.OPEN
    await h.fail(10.2, FailureCause.HTTP_429, detail)
    assert h.repo.breakers[detail] == opened
    assert until(h, detail) == 70.1


async def test_timeline_T5_mixed_trials() -> None:  # noqa: N802
    h = Harness()
    await h.fail(0, FailureCause.CAPTCHA)
    await h.fail(0, FailureCause.CAPTCHA)
    assert until(h) == 300
    assert (await h.allow(300)).allowed
    assert (await h.allow(301)).allowed
    denied = await h.allow(302)
    assert not denied.allowed
    assert denied.retry_after_s == 5.0
    await h.ok(303)
    await h.fail(304, FailureCause.HTTP_5XX)
    record = h.repo.breakers[SEARCH]
    assert record.state is BreakerState.OPEN
    assert record.multiplier == 2
    assert until(h) == 364


async def test_timeline_T6_restart_and_lost_trial() -> None:  # noqa: N802
    h = Harness()
    await h.fail(0, FailureCause.CAPTCHA)
    await h.fail(0, FailureCause.CAPTCHA)
    h.restart()
    denied = await h.allow(120)
    assert not denied.allowed
    assert denied.retry_after_s == 180
    assert (await h.allow(300)).allowed
    assert (await h.allow(301)).allowed
    assert not (await h.allow(310)).allowed
    renewed = await h.allow(422)
    assert renewed.allowed
    await h.ok(424)
    assert (await h.allow(425)).allowed
    await h.ok(427)
    assert h.stored_state() is BreakerState.CLOSED
    h.at(427 + 3600)
    assert await h.breaker.sweep() == 0
    h.at(427 + 3601)
    assert await h.breaker.sweep() == 1
    assert SEARCH not in h.repo.breakers
    assert SEARCH not in h.breaker.targets
    fresh = await h.breaker.allow(SEARCH)
    assert fresh.allowed
    assert fresh.state is BreakerState.CLOSED
