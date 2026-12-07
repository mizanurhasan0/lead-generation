"""Plan stage (06 A4.3): resolve the area once, persist the initial cells per keyword.

Re-running the stage changes nothing: the stored area is reused and ``add_cells`` ignores
existing ``(job_id, keyword, cell_id)`` rows.
"""

import structlog

from leadatlas.domain import GeoArea
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps

_log = structlog.get_logger(__name__)


def unique_keywords(keywords: tuple[str, ...]) -> tuple[str, ...]:
    """Strip and drop case-insensitive duplicates, keeping the first spelling and the order."""
    seen: set[str] = set()
    kept: list[str] = []
    for keyword in keywords:
        text = keyword.strip()
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            kept.append(text)
    return tuple(kept)


async def resolve_area(deps: Deps, ctx: RunContext) -> GeoArea:
    """The stored area, or a fresh geocode that is stored before anything else happens."""
    if ctx.job.area is not None:
        return ctx.job.area
    area = await deps.geocoder.resolve(ctx.spec.location)
    await deps.jobs.set_area(ctx.job.id, area)
    return area


async def run_plan(deps: Deps, ctx: RunContext) -> None:
    """Resolve the area and add the initial cells of every keyword in planner order."""
    area = await resolve_area(deps, ctx)
    ctx.area = area
    cells = deps.planner.initial_cells(area, ctx.spec.grid)
    for keyword in unique_keywords(ctx.spec.keywords):
        await deps.jobs.add_cells(ctx.job.id, keyword, cells)
    counts = await deps.jobs.get_counts(ctx.job.id)
    ctx.progress.sync_counts(counts)
    _log.info("plan.finished", cells=len(cells), cells_total=sum(counts.cells.values()))
    await ctx.progress.flush()
