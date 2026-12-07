"""Processing of one claimed cell (06 A4.4 "process cell"): retries, split, truncation, finish."""

import structlog

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    Cell,
    CellQuery,
    CellStatus,
    CollectResult,
    FormatChanged,
    PlaceCollector,
    StopReason,
    TruncationReason,
)
from leadatlas.jobs.block_policy import CellEnd, CellOutcome, collect_with_retries
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps
from leadatlas.jobs.events import cell_signal, publish_safely
from leadatlas.jobs.ingest import CellTally, ingest_places

SPLIT_CHILDREN = 4
"""``GridPlanner.split`` always returns four children (01 section 4.3)."""

_log = structlog.get_logger(__name__)


def build_query(ctx: RunContext, keyword: str, cell: Cell) -> CellQuery:
    """The query of step 1, carrying the remaining result budget as a hint."""
    area = ctx.require_area()
    return CellQuery(
        keyword=keyword,
        cell=cell,
        language=ctx.spec.language,
        country_code=area.country_code or ctx.spec.country_code,
        max_results=ctx.budget.remaining,
        saturation_threshold=ctx.spec.grid.saturation_threshold,
    )


async def finish(  # noqa: PLR0913, PLR0917 - one cell row write plus its event
    deps: Deps,
    ctx: RunContext,
    keyword: str,
    cell: Cell,
    status: CellStatus,
    tally: CellTally,
    *,
    truncated: TruncationReason | None = None,
) -> None:
    """Write the cell's final status, refresh the counters from rows, publish the event."""
    await deps.jobs.finish_cell(
        ctx.job.id,
        keyword,
        cell.id,
        status,
        found=tally.found,
        new=tally.new,
        truncated_reason=truncated,
    )
    ctx.progress.sync_counts(await deps.jobs.get_counts(ctx.job.id))
    signal = cell_signal(
        ctx.job.id,
        keyword,
        cell,
        status,
        found=tally.found,
        new=tally.new,
        saturated_unsplit=truncated is not None,
    )
    await publish_safely(deps.signals, signal)
    _log.info("cell.finished", status=status, found=tally.found, new=tally.new)


class CellProcessor:
    """Runs the steps of A4.4 for one ``(keyword, cell)`` claim."""

    def __init__(
        self, deps: Deps, ctx: RunContext, collector: PlaceCollector, keyword: str, cell: Cell
    ) -> None:
        self._deps = deps
        self._ctx = ctx
        self._collector = collector
        self._keyword = keyword
        self._cell = cell
        self._tally = CellTally()

    async def run(self) -> None:
        """Collect, then finish the cell according to the outcome."""
        deps, ctx = self._deps, self._ctx
        try:
            outcome = await self._collect_guarded()
        except FormatChanged:
            ctx.stop.request(StopReason.FORMAT_CHANGED, scope="stage")
            await self._record_format_changed()
            return  # the cell stays RUNNING and is released at finish
        except Exception:  # boundary: one cell (06 A4.11)
            _log.error("cell.failed", exc_info=True)
            ctx.counters["cell_failed"] += 1
            await self._finish(CellStatus.FAILED)
            if ctx.errors is not None and ctx.errors.record_error():
                ctx.stop.request(StopReason.ERROR_BUDGET, scope="stage")
            return
        if outcome.end is CellEnd.BLOCKED:
            await self._finish(CellStatus.BLOCKED)
            ctx.blocked_streak += 1
            if ctx.blocked_streak >= deps.settings.block_max_cells_before_stop:
                ctx.stop.request(StopReason.BLOCKED, scope="stage")
        elif outcome.end is CellEnd.CLEAN and outcome.result is not None:
            ctx.blocked_streak = 0
            if ctx.errors is not None:
                ctx.errors.record_ok()
            await self._conclude(outcome.result)
            await self._check_trip_wire()

    async def _collect_guarded(self) -> CellOutcome:
        query = build_query(self._ctx, self._keyword, self._cell)
        outcome = await self._attempt(query)
        hint = query.max_results
        remaining = self._ctx.budget.remaining
        if (
            outcome.end is CellEnd.CLEAN
            and outcome.result is not None
            and hint is not None
            and len(outcome.result.places) >= hint
            and remaining is not None
            and remaining > 0
        ):
            _log.info("cell.recollect_without_hint", hint=hint, remaining=remaining)
            outcome = await self._attempt(query.model_copy(update={"max_results": None}))
        return outcome

    async def _attempt(self, query: CellQuery) -> CellOutcome:
        async def call() -> CollectResult:
            return await self._collector.collect(query)

        return await collect_with_retries(
            self._deps, self._ctx, target=TARGET_GOOGLE_SEARCH, call=call, ingest=self._ingest
        )

    async def _ingest(self, result: CollectResult) -> None:
        if self._ctx.drift is not None:
            self._ctx.drift.add_collect(result)
        await ingest_places(self._deps, self._ctx, result.places, self._tally)

    async def _conclude(self, result: CollectResult) -> None:
        deps, ctx, cell = self._deps, self._ctx, self._cell
        if not result.saturated:
            await self._finish(CellStatus.DONE)
            return
        if ctx.budget.exhausted():
            await self._finish(CellStatus.DONE)
            ctx.stop.request(StopReason.MAX_RESULTS, scope="stage")
            return
        grid = ctx.spec.grid
        can_split = deps.planner.can_split(cell, grid)
        children = deps.planner.split(cell) if can_split else ()
        if can_split and await self._split_fits(children):
            await deps.jobs.add_cells(ctx.job.id, self._keyword, children)
            await self._finish(CellStatus.SPLIT)
            return
        if cell.depth >= grid.max_depth:
            reason = TruncationReason.MAX_DEPTH
        elif not can_split:
            reason = TruncationReason.MIN_CELL_SIZE
        else:
            reason = TruncationReason.MAX_CELLS
        _log.warning("cell.saturated_unsplit", reason=reason, depth=cell.depth)
        await self._finish(CellStatus.DONE, truncated=reason)

    async def _split_fits(self, children: tuple[Cell, ...]) -> bool:
        """Whether the children fit the cell budget of the keyword.

        Children that already exist (a replay after a crash between ``add_cells`` and
        ``finish(SPLIT)``) are not counted twice.
        """
        deps, ctx = self._deps, self._ctx
        counts = await deps.jobs.get_counts(ctx.job.id)
        used = counts.cells_by_keyword.get(self._keyword, 0)
        if used + SPLIT_CHILDREN <= ctx.spec.grid.max_cells:
            return True
        ids = {c.id for c in children}
        known = {
            r.cell.id
            for r in await deps.jobs.list_cells(ctx.job.id)
            if r.keyword == self._keyword and r.cell.id in ids
        }
        return used + len(ids - known) <= ctx.spec.grid.max_cells

    async def _check_trip_wire(self) -> None:
        ctx = self._ctx
        if ctx.drift is None or ctx.stop.raised(StopReason.FORMAT_CHANGED):
            return
        if self._deps.drift.tripped(ctx.drift):
            ctx.stop.request(StopReason.FORMAT_CHANGED, scope="stage")
            await self._record_format_changed()

    async def _record_format_changed(self) -> None:
        if self._ctx.drift is not None:
            await self._deps.drift.record_format_changed(self._ctx.job.id, self._ctx.drift)

    async def _finish(
        self, status: CellStatus, *, truncated: TruncationReason | None = None
    ) -> None:
        await finish(
            self._deps,
            self._ctx,
            self._keyword,
            self._cell,
            status,
            self._tally,
            truncated=truncated,
        )
