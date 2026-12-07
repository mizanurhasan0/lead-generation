"""Ingest of places: normalise, classify, upsert, link, budget (06 A4.5).

Places are processed in the order returned. One bad record never stops a cell: its exception
is logged with the dedup key only and counted. A result where at least 3 places and more than
half of them failed makes the cell fail.
"""

from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from leadatlas.domain import BusinessId, Place, UpsertResult, WebsiteKind
from leadatlas.jobs.context import RunContext
from leadatlas.jobs.deps import Deps

MIN_PLACES_FOR_CELL_FAILURE = 3
"""A cell fails on bad places only when at least this many places were in one result."""

_log = structlog.get_logger(__name__)


class CellIngestFailed(Exception):  # noqa: N818 - named for the event it reports
    """More than half of a result's places (and at least 3) failed to ingest."""


@dataclass(slots=True)
class CellTally:
    """What one claim of one cell linked: ``found`` new to the job, ``new`` never seen before."""

    found: int = 0
    new: int = 0


def effective_country(ctx: RunContext, place: Place) -> str | None:
    """Country for phone parsing: the place's, else the area's, else the job hint."""
    area = ctx.require_area()
    return place.address.country_code or area.country_code or ctx.spec.country_code


async def upsert_place(deps: Deps, ctx: RunContext, place: Place) -> UpsertResult:
    """Normalise the phone, classify the website and upsert the business (steps 1-3)."""
    phone = None
    if place.phone_raw is not None:
        phone = deps.phones.normalize(place.phone_raw, effective_country(ctx, place))
    kind = deps.classifier.classify(place.website_url)
    domain = None
    if kind is WebsiteKind.SITE and place.website_url is not None:
        domain = deps.classifier.registrable_domain(place.website_url)
    return await deps.businesses.upsert(place, phone, kind, website_domain=domain)


async def ingest_place(deps: Deps, ctx: RunContext, place: Place, tally: CellTally) -> bool:
    """Upsert one place and link it to the job (steps 1-6).

    An in-area place holds a budget slot from before the first ``await`` until it is linked or
    given up. Returns ``False`` when the budget has no slot left for an in-area place.
    """
    area = ctx.require_area()
    distance = deps.distance_from_center_m(area, place.location)
    in_area = deps.is_in_area(area, place.location, strict_clip=ctx.spec.grid.strict_clip)
    if in_area and not await ctx.budget.reserve():
        return False
    linked = False
    try:
        result = await upsert_place(deps, ctx, place)
        linked = await deps.jobs.link_result(
            ctx.job.id, BusinessId(result.business_id), distance_m=distance, in_area=in_area
        )
    finally:
        if in_area:
            ctx.budget.settle(linked=linked)
    if not linked:
        return True
    tally.found += 1
    ctx.progress.add("places_found")
    if result.created:
        tally.new += 1
        ctx.progress.add("places_new")
    return True


async def ingest_places(
    deps: Deps, ctx: RunContext, places: Sequence[Place], tally: CellTally
) -> None:
    """Ingest ``places`` in order; raises ``CellIngestFailed`` when too many of them fail."""
    failed = 0
    for index, place in enumerate(places):
        if ctx.budget.exhausted():
            _drop_over_budget(len(places) - index)
            break
        try:
            accepted = await ingest_place(deps, ctx, place, tally)
        except Exception:  # boundary: one bad record never stops a cell (06 A4.11)
            failed += 1
            ctx.counters["place_failed"] += 1
            _log.error("place.failed", dedup_key=place.ids.dedup_key(), exc_info=True)
            continue
        if not accepted:
            _drop_over_budget(len(places) - index)
            break
    if len(places) >= MIN_PLACES_FOR_CELL_FAILURE and failed * 2 > len(places):
        msg = f"{failed} of {len(places)} places failed to ingest"
        raise CellIngestFailed(msg)


def _drop_over_budget(count: int) -> None:
    """Count the rest of a result as dropped over the budget: logged, not stored (06 A4.5)."""
    _log.info("place.dropped_over_budget", count=count)
