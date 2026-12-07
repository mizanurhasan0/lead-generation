"""Breaker-gated Google calls and the block retry sequence of one cell (06 A5).

Order for every Google call: semaphore, ``breaker.allow``, ``limiter.acquire`` (first request
only), the call, then exactly one ``record_success`` / ``record_failure`` by the caller. Waits
follow rule W: a wait of ``w`` seconds is taken only if ``w <= block_max_wait_s`` and it ends
before the deadline; every wait is a ``StopController.sleep``, so cancel and deadline cut it.
"""

import asyncio
import enum
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import structlog

from leadatlas.domain import BlockEvent, BlockSignal, CollectResult, StopReason
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.events import block_signal, publish_safely
from leadatlas.reliability import cause_from_block

_log = structlog.get_logger(__name__)


class Guard(enum.Enum):
    """Why a guarded call sent no request."""

    REFUSED = "refused"  # the breaker wait broke rule W
    STOPPED = "stopped"  # a stop was active or interrupted the wait


class CellEnd(enum.Enum):
    """How the retry sequence of one cell ended."""

    CLEAN = "clean"  # a result without a block
    BLOCKED = "blocked"  # the cell is BLOCKED (the caller finishes it)
    LEFT_RUNNING = "left_running"  # no conclusion; released to PENDING later


@dataclass(frozen=True, slots=True)
class CellOutcome:
    """Result of ``collect_with_retries``: the end and, when clean, the last result."""

    end: CellEnd
    result: CollectResult | None = None


def wait_allowed(deps: Deps, ctx: RunContext, seconds: float) -> bool:
    """Rule W: the wait fits ``block_max_wait_s`` and ends before the run's deadline."""
    if seconds > deps.settings.block_max_wait_s:
        return False
    return deps.clock.now() + timedelta(seconds=seconds) < ctx.deadline_at


async def guarded_call[T](
    deps: Deps,
    ctx: RunContext,
    *,
    target: str,
    gate: asyncio.Semaphore,
    call: Callable[[], Awaitable[T]],
) -> T | Guard:
    """Run ``call`` once the breaker allows ``target``, waiting out cooldowns under rule W."""
    while True:
        if ctx.stop.stage_stopped():
            return Guard.STOPPED
        async with gate:
            decision = await deps.breaker.allow(target)
            if decision.allowed:
                await deps.limiter.acquire(target)
                return await call()
        wait = decision.retry_after_s
        if wait is None:
            wait = deps.settings.breaker_half_open_retry_s
        allowed = wait_allowed(deps, ctx, wait)
        signal = block_signal(ctx.job.id, target, None, retry_after_s=wait, waiting=allowed)
        await publish_safely(deps.signals, signal)
        if not allowed:
            _log.warning("block.wait_refused", target=target, retry_after_s=wait)
            return Guard.REFUSED
        _log.warning("block.wait", target=target, retry_after_s=wait)
        if not await ctx.stop.sleep(wait):
            return Guard.STOPPED


async def record_block(deps: Deps, ctx: RunContext, block: BlockSignal) -> None:
    """Count the block against its target's breaker and store a block event."""
    await deps.breaker.record_failure(block.target, cause_from_block(block.kind))
    event = BlockEvent(
        target=block.target,
        kind=block.kind,
        detail=block.detail,
        job_id=ctx.job.id,
        observed_at=block.observed_at,
    )
    await deps.health.add_block_event(event)
    _log.warning("block.detected", target=block.target, kind=block.kind, detail=block.detail)
    signal = block_signal(ctx.job.id, block.target, block.kind, retry_after_s=None, waiting=False)
    await publish_safely(deps.signals, signal)


async def collect_with_retries(  # noqa: PLR0911 - one return per A5.2 outcome
    deps: Deps,
    ctx: RunContext,
    *,
    target: str,
    call: Callable[[], Awaitable[CollectResult]],
    ingest: Callable[[CollectResult], Awaitable[None]],
) -> CellOutcome:
    """The cell sequence of A5.2: one try plus one retry per ``block_retry_waits_s`` entry.

    ``ingest`` runs after every attempt, blocked or not, so places returned with a block are
    kept. Stage stops for ``BLOCKED`` are requested here; the caller finishes the cell.
    """
    waits = deps.settings.block_retry_waits_s
    blocked_before = False
    for attempt in range(len(waits) + 1):
        outcome = await guarded_call(
            deps, ctx, target=target, gate=deps.gates.google_search, call=call
        )
        if outcome is Guard.STOPPED:
            return CellOutcome(CellEnd.LEFT_RUNNING)
        if outcome is Guard.REFUSED:
            ctx.stop.request(StopReason.BLOCKED, scope="stage")
            end = CellEnd.BLOCKED if blocked_before else CellEnd.LEFT_RUNNING
            return CellOutcome(end)
        # The breaker outcome is recorded first, so an ingest failure cannot hide a block (or
        # leave a granted half-open trial unreported).
        if outcome.block is None:
            await deps.breaker.record_success(target)
        else:
            await record_block(deps, ctx, outcome.block)
        await ingest(outcome)
        if outcome.block is None:
            return CellOutcome(CellEnd.CLEAN, outcome)
        blocked_before = True
        if attempt == len(waits):
            return CellOutcome(CellEnd.BLOCKED)
        wait = waits[attempt]
        if not wait_allowed(deps, ctx, wait):
            ctx.stop.request(StopReason.BLOCKED, scope="stage")
            return CellOutcome(CellEnd.BLOCKED)
        if not await ctx.stop.sleep(wait):
            return CellOutcome(CellEnd.LEFT_RUNNING)
    return CellOutcome(CellEnd.LEFT_RUNNING)  # pragma: no cover - the loop always returns
