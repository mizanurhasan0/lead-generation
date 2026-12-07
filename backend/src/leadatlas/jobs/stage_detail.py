"""Detail stage (06 A4.6, A5.3; ``HYBRID`` only): fill missing fields of in-area results.

No per-item waits: a blocked item is skipped and left unchecked, so a resume retries it.
``block_max_cells_before_stop`` consecutive blocked items, or a refused breaker wait, stop the
stage with ``BLOCKED``; enrich and score still run.
"""

import asyncio
from collections.abc import Iterator

import structlog

from leadatlas.domain import (
    TARGET_GOOGLE_DETAIL,
    BlockSignal,
    BusinessId,
    DetailResult,
    FormatChanged,
    JobStage,
    Place,
    StopReason,
)
from leadatlas.jobs.block_policy import Guard, guarded_call, record_block
from leadatlas.jobs.context import ErrorBudget, RunContext
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.ingest import upsert_place
from leadatlas.jobs.stage_collect import record_drift
from leadatlas.reliability import DriftCounter

REQUIRED_FIELDS = frozenset({"phone_raw", "website_url", "hours"})
"""Fields the detail stage tries to fill (01 section 6 step 3)."""

_log = structlog.get_logger(__name__)


def needed_fields(place: Place) -> frozenset[str]:
    """The required fields that are still unknown on ``place``."""
    return frozenset(name for name in REQUIRED_FIELDS if getattr(place, name) is None)


class DetailStage:
    """One run of the detail stage over the candidate list."""

    def __init__(self, deps: Deps, ctx: RunContext) -> None:
        self._deps = deps
        self._ctx = ctx
        self._streak = 0
        self._errors = ErrorBudget(
            deps.settings.error_budget_consecutive, deps.settings.error_budget_total
        )
        self._drift = DriftCounter.from_settings(JobStage.DETAILING, deps.settings)

    async def run(self) -> None:
        """Detail every candidate with ``google_detail_concurrency`` workers."""
        deps, ctx = self._deps, self._ctx
        candidates = await deps.jobs.list_detail_candidates(
            ctx.job.id,
            required=REQUIRED_FIELDS,
            recheck_after_s=deps.settings.detail_recheck_ttl_s,
        )
        ctx.progress.set(details_total=len(candidates), details_done=0)
        items = iter(candidates)
        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(deps.settings.google_detail_concurrency):
                    group.create_task(self._worker(items))
        except BaseException:
            await record_drift(deps, ctx.job.id, self._drift, best_effort=True)
            raise
        await record_drift(deps, ctx.job.id, self._drift, best_effort=False)

    async def _worker(self, items: Iterator[tuple[BusinessId, Place]]) -> None:
        ctx = self._ctx
        for business_id, place in items:
            if ctx.stop.stage_stopped():
                return
            if await self._deps.jobs.is_cancel_requested(ctx.job.id):
                ctx.stop.request(StopReason.CANCELLED, scope="job", hard=True)
                return
            with structlog.contextvars.bound_contextvars(target=TARGET_GOOGLE_DETAIL):
                await self._item(business_id, place)

    async def _item(self, business_id: BusinessId, place: Place) -> None:
        deps, ctx = self._deps, self._ctx
        needed = needed_fields(place)

        async def call() -> DetailResult:
            return await deps.detail.enrich(place, needed)

        try:
            outcome = await guarded_call(
                deps, ctx, target=TARGET_GOOGLE_DETAIL, gate=deps.gates.google_detail, call=call
            )
            if outcome is Guard.REFUSED:
                ctx.stop.request(StopReason.BLOCKED, scope="stage")
                return
            if outcome is Guard.STOPPED:
                return
            self._drift.add_detail(outcome)
            if outcome.block is not None:
                await self._blocked(outcome.block)
                return
            await deps.breaker.record_success(TARGET_GOOGLE_DETAIL)
            self._streak = 0
            if outcome.filled:
                await upsert_place(deps, ctx, outcome.place)
            await deps.businesses.mark_detail_checked(business_id, deps.clock.now())
            ctx.progress.add("details_done")
            self._errors.record_ok()
        except FormatChanged:
            ctx.stop.request(StopReason.FORMAT_CHANGED, scope="stage")
            await deps.drift.record_format_changed(ctx.job.id, self._drift)
        except Exception:  # boundary: one detail item (06 A4.11)
            _log.error("detail.failed", business_id=str(business_id), exc_info=True)
            ctx.counters["detail_failed"] += 1
            if self._errors.record_error():
                ctx.stop.request(StopReason.ERROR_BUDGET, scope="stage")

    async def _blocked(self, block: BlockSignal) -> None:
        await record_block(self._deps, self._ctx, block)
        self._streak += 1
        if self._streak >= self._deps.settings.block_max_cells_before_stop:
            self._ctx.stop.request(StopReason.BLOCKED, scope="stage")


async def run_detail(deps: Deps, ctx: RunContext) -> None:
    """Run the detail stage of ``ctx``'s job."""
    await DetailStage(deps, ctx).run()
