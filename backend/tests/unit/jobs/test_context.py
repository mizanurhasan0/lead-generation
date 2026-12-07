"""``StopController``, budgets, ``aio`` helpers and the finish rules."""

import asyncio

import pytest

from leadatlas.domain import (
    CellStatus,
    GeocoderUnavailable,
    JobCounts,
    JobStatus,
    LocationNotFound,
    StopReason,
)
from leadatlas.jobs.aio import cancel_and_wait, race_sleep, wait_event
from leadatlas.jobs.context import ErrorBudget, ResultBudget, StopController
from leadatlas.jobs.finish import (
    UNFINISHED_ERROR,
    FinalStatus,
    error_text,
    final_status,
    redact,
    unwrap,
)
from tests.integration.pipeline.simclock import SimClock


async def test_stop_first_reason_and_scopes(sim: SimClock) -> None:
    stop = StopController(sim)
    stop.request(StopReason.BLOCKED, scope="stage")
    stop.request(StopReason.MAX_DURATION, scope="job")
    stop.request(StopReason.BLOCKED, scope="stage")
    assert stop.first_reason is StopReason.BLOCKED
    assert stop.reasons == [StopReason.BLOCKED, StopReason.MAX_DURATION]
    assert stop.job_stopped()
    stop.begin_stage()
    assert stop.stage_stopped()  # a job stop survives the next stage
    assert stop.hard_reason is None  # no hard stop was requested so far


async def test_stage_stop_cleared_by_begin_stage(sim: SimClock) -> None:
    stop = StopController(sim)
    stop.request(StopReason.FORMAT_CHANGED, scope="stage")
    assert stop.stage_stopped()
    stop.begin_stage()
    assert not stop.stage_stopped()
    assert stop.raised(StopReason.FORMAT_CHANGED)


async def test_stop_sleep_interrupted_and_full(sim: SimClock) -> None:
    stop = StopController(sim)
    assert await stop.sleep(30) is True
    assert sim.elapsed() == 30
    assert await stop.sleep(0) is True

    async def later() -> None:
        await sim.sleep(10)
        stop.request(StopReason.CANCELLED, scope="job", hard=True)

    slept, _ = await asyncio.gather(stop.sleep(300), later())
    assert slept is False
    assert sim.elapsed() == 40
    assert await stop.sleep(5) is False
    await stop.wait_hard()
    assert stop.hard_reason is StopReason.CANCELLED


async def test_result_budget() -> None:
    unlimited = ResultBudget(None)
    assert await unlimited.reserve()
    unlimited.settle(linked=True)
    assert unlimited.remaining is None
    assert not unlimited.exhausted()
    budget = ResultBudget(2)
    assert await budget.reserve()
    assert await budget.reserve()
    assert (budget.remaining, budget.exhausted()) == (2, False)  # nothing is linked yet
    third = asyncio.ensure_future(budget.reserve())
    await asyncio.sleep(0)
    assert not third.done()  # both slots are held: the third place waits, it is not dropped
    budget.settle(linked=False)  # a duplicate or a failure gives its slot back
    assert await third  # although the other reservation is still in flight
    budget.settle(linked=True)
    assert (budget.remaining, budget.exhausted()) == (1, False)
    budget.settle(linked=True)
    assert (budget.remaining, budget.exhausted()) == (0, True)  # final
    assert not await budget.reserve()


async def test_result_budget_waiter_sees_the_limit() -> None:
    budget = ResultBudget(2)
    assert await budget.reserve()
    assert await budget.reserve()
    waiter = asyncio.ensure_future(budget.reserve())
    await asyncio.sleep(0)
    assert not waiter.done()
    budget.settle(linked=True)  # linked: no slot is freed, the waiter keeps waiting
    await asyncio.sleep(0)
    assert not waiter.done()
    budget.settle(linked=True)  # the last reservation linked: the limit is reached for good
    assert not await waiter
    assert budget.exhausted()
    assert ResultBudget(-4).remaining == 0


def test_error_budget_consecutive_and_total() -> None:
    errors = ErrorBudget(3, 5)
    assert not errors.record_error()
    assert not errors.record_error()
    errors.record_ok()
    assert not errors.record_error()
    assert not errors.record_error()
    assert errors.record_error()  # total 5
    consecutive = ErrorBudget(2, 10)
    consecutive.record_error()
    assert consecutive.record_error()


def counts(**cells: int) -> JobCounts:
    return JobCounts(cells={CellStatus(k): v for k, v in cells.items()})


CANCELLED = FinalStatus(JobStatus.CANCELLED, StopReason.CANCELLED)
S = StopReason


@pytest.mark.parametrize(
    ("reason", "cancelled", "cells", "expected"),
    [
        (S.BLOCKED, True, {"done": 1}, CANCELLED),
        (S.CANCELLED, False, {}, CANCELLED),
        (S.MAX_DURATION, False, {"pending": 3}, FinalStatus(JobStatus.PARTIAL, S.MAX_DURATION)),
        (None, False, {"done": 1, "blocked": 1}, FinalStatus(JobStatus.PARTIAL, S.BLOCKED)),
        (None, False, {"done": 1, "failed": 1}, FinalStatus(JobStatus.PARTIAL, S.ERROR_BUDGET)),
        (
            None,
            False,
            {"done": 1, "pending": 1},
            FinalStatus(JobStatus.FAILED, error=UNFINISHED_ERROR),
        ),
        (None, False, {"done": 1, "skipped": 2}, FinalStatus(JobStatus.PARTIAL, S.MAX_RESULTS)),
        (None, False, {"done": 3, "split": 1}, FinalStatus(JobStatus.COMPLETED)),
    ],
)
def test_final_status_table(
    reason: StopReason | None, cancelled: bool, cells: dict[str, int], expected: FinalStatus
) -> None:
    assert final_status(reason, cancelled=cancelled, counts=counts(**cells)) == expected


def test_error_text_and_redaction() -> None:
    assert error_text(LocationNotFound("no area")) == "location_not_found: no area"
    assert error_text(GeocoderUnavailable("503")) == "geocoder_unavailable: 503"
    assert error_text(RuntimeError()) == "RuntimeError"
    leaked = error_text(RuntimeError("postgresql://u:secret@db/x token=abc " + "x" * 400))
    assert "secret" not in leaked
    assert "abc" not in leaked
    assert len(leaked) == 300
    assert redact("http://a:b@h/") == "http://***@h/"


def test_unwrap_single_member_groups() -> None:
    inner = ValueError("x")
    assert unwrap(ExceptionGroup("g", [ExceptionGroup("h", [inner])])) is inner
    group = ExceptionGroup("g", [ValueError(), KeyError()])
    assert unwrap(group) is group


async def test_race_sleep_and_wait_event(sim: SimClock) -> None:
    async def slow() -> int:
        await sim.sleep(100)
        return 1

    async def fast() -> int:
        await sim.sleep(1)
        return 2

    with pytest.raises(TimeoutError):
        await race_sleep(sim, slow(), 10)
    assert await race_sleep(sim, fast(), 10) == 2
    event = asyncio.Event()
    assert await wait_event(sim, event, 5) is False
    event.set()
    assert await wait_event(sim, event, 5) is True


async def test_cancel_and_wait_reports_abandoned(sim: SimClock) -> None:
    async def stubborn() -> None:
        try:
            await sim.sleep(1000)
        except asyncio.CancelledError:
            await sim.sleep(100)  # ignores the cancel for a while

    async def polite() -> None:
        await sim.sleep(1000)

    task_a = asyncio.ensure_future(stubborn())
    task_b = asyncio.ensure_future(polite())
    await sim.sleep(0)
    abandoned = await cancel_and_wait([task_a, task_b], sim, 15)
    assert abandoned == (task_a,)
    assert task_b.cancelled()
    assert await cancel_and_wait([task_b], sim, 15) == ()
    await asyncio.gather(task_a, return_exceptions=True)
