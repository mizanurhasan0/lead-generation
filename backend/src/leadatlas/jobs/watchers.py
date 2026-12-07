"""The two watcher tasks of a run (06 A4.2 step 5): the deadline and the cancel flag."""

import asyncio

import structlog

from leadatlas.domain import StopReason
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps

_log = structlog.get_logger(__name__)


async def deadline_watch(deps: Deps, ctx: RunContext, scoring: asyncio.Event) -> None:
    """Raise ``MAX_DURATION`` at the deadline and turn it hard ``stop_grace_s`` later.

    The watcher stays alive through scoring, so a deadline that falls inside scoring still
    makes the job ``PARTIAL(MAX_DURATION)``. Scoring runs after every stop but a cancel: once
    ``scoring`` is set the stop is no longer turned hard, because nothing in flight may be
    cancelled on its account any more.
    """
    clock = deps.clock
    await clock.sleep(max((ctx.deadline_at - clock.now()).total_seconds(), 0.0))
    ctx.stop.request(StopReason.MAX_DURATION, scope="job")
    await clock.sleep(deps.settings.stop_grace_s)
    if not scoring.is_set():
        ctx.stop.request(StopReason.MAX_DURATION, scope="job", hard=True)


async def cancel_watch(deps: Deps, ctx: RunContext) -> None:
    """Request a hard ``CANCELLED`` as soon as the job's cancel flag is seen."""
    while True:
        await deps.clock.sleep(deps.settings.cancel_poll_interval_s)
        try:
            requested = await deps.jobs.is_cancel_requested(ctx.job.id)
        except Exception:  # boundary: a failed poll is retried on the next tick
            _log.warning("cancel.poll_failed", exc_info=True)
            continue
        if requested:
            ctx.stop.request(StopReason.CANCELLED, scope="job", hard=True)
            return
