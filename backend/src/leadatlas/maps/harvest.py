"""Branch D: read the place pages of feed links the state did not cover (02 §4.4, links mode).

Only used with ``maps_scroll_data_source = "links"``; ADR-0004 made network capture the
default. At most ``maps_place_page_concurrency`` pages at once, each after a ``google.detail``
limiter acquire. A block on any page stops the harvest; places read so far are kept. The
harvest also ends when the result budget is met (``MAX_RESULTS``) or the collect budget runs
out (``BUDGET``: an incomplete search, never a saturated cell). A page that is closed under us
is an abort, not an error: it ends the harvest as ``PageClosedError`` (bare) and the collector
reports ``cancelled``. ``FormatChanged`` is the only exception that leaves the task group, and
it leaves it bare.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit

from leadatlas.domain import (
    TARGET_GOOGLE_DETAIL,
    BlockSignal,
    FormatChanged,
    Place,
    PlaceSource,
)
from leadatlas.maps.browser import MapsPage, NavigationError, PageClosedError
from leadatlas.maps.browser_manager import BrowserSession
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.page_reader import StateReader, page_verdict, seconds_left, wait_end
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.signals import make_signal
from leadatlas.maps.urls import (
    GOOGLE_ORIGIN,
    is_maps_link,
    on_origin,
    parse_place_href,
    with_language,
)

PAGE_ATTEMPTS = 2
"""02 §4.4 step 4: a failed place page is retried once, then skipped."""


@dataclass(frozen=True, slots=True)
class HarvestPlan:
    """What one harvest must respect: the language pin, the collect deadline, the result budget."""

    language: str
    deadline: datetime
    max_results: int | None = None


@dataclass(frozen=True, slots=True)
class HarvestStop:
    """How a harvest ended: the block it hit, and a cause that replaces the scroll's own."""

    block: BlockSignal | None = None
    cause: StopCause | None = None


@dataclass(frozen=True, slots=True)
class _Failed:
    pass


_FAILED = _Failed()


@dataclass(frozen=True, slots=True)
class _Unread:
    """The collect budget ended before the link could be read: neither read nor failed."""


_UNREAD = _Unread()


@dataclass(frozen=True, slots=True)
class _Closed:
    """The page, or its context, was closed under the read: an abort, never a refusal."""

    error: PageClosedError


type Outcome = Place | BlockSignal | _Failed | _Unread | _Closed
"""What reading one link produced."""


def clean_place_link(link: str) -> str:
    """The link without query and fragment (the stored ``maps_url``)."""
    parts = urlsplit(link)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _format_changed(exc: BaseException) -> FormatChanged | None:
    """The first ``FormatChanged`` in ``exc`` or its nested groups, else ``None``."""
    if isinstance(exc, FormatChanged):
        return exc
    if not isinstance(exc, BaseExceptionGroup):
        return None
    for inner in exc.exceptions:
        found = _format_changed(inner)
        if found is not None:
            return found
    return None


def _chunk_size(width: int, plan: HarvestPlan, gathered: int) -> int:
    """How many pages to open at once: never more than the results still wanted."""
    return width if plan.max_results is None else min(width, plan.max_results - gathered)


def unread_links(links: Sequence[str], gathered: Gathered) -> list[str]:
    """Links whose ``place_id`` or ``data_id`` no gathered place already has (step 3)."""
    data_ids = {p.ids.data_id for p in gathered.places if p.ids.data_id is not None}
    place_ids = {p.ids.place_id for p in gathered.places if p.ids.place_id is not None}
    out: list[str] = []
    for link in links:
        href = parse_place_href(link)
        if href.data_id in data_ids or href.place_id in place_ids:
            continue
        out.append(link)
    return out


class PlaceHarvest:
    """Reads place pages for one search session."""

    def __init__(self, deps: MapsDeps, reader: StateReader, origin: str = GOOGLE_ORIGIN) -> None:
        self._deps = deps
        self._reader = reader
        self._origin = origin

    async def run(
        self,
        session: BrowserSession,
        links: Sequence[str],
        gathered: Gathered,
        plan: HarvestPlan,
    ) -> HarvestStop:
        """Read every unread link until a block, the collect budget or the result budget ends
        the harvest; places read so far are kept.

        Raises ``PageClosedError`` when a page was closed under the harvest.
        """
        # A feed href that leaves the Maps hosts is never opened (02 §4.4; finding R1-3).
        todo = [link for link in unread_links(links, gathered) if is_maps_link(link)]
        width = self._deps.tuning.place_page_concurrency
        failed = 0
        closed: PageClosedError | None = None
        stop = HarvestStop()
        start = unread = 0
        while start < len(todo):
            size = _chunk_size(width, plan, len(gathered))
            if size <= 0:
                stop = HarvestStop(cause=StopCause.MAX_RESULTS)
                break
            if self._deps.clock.now() >= plan.deadline:
                unread += len(todo) - start
                break
            outcomes = await self._read_chunk(session, todo[start : start + size], plan)
            start += len(outcomes)
            failed += sum(1 for o in outcomes if o is _FAILED)
            unread += sum(1 for o in outcomes if o is _UNREAD)
            gathered.add_places(o for o in outcomes if isinstance(o, Place))
            block = next((o for o in outcomes if isinstance(o, BlockSignal)), None)
            if block is not None:
                stop = HarvestStop(block=block)
                break
            if any(isinstance(o, _Closed) for o in outcomes):
                closed = next(o.error for o in outcomes if isinstance(o, _Closed))
                break  # an abort: the pages still unread would be closed as well
            if plan.max_results is not None and len(gathered) >= plan.max_results:
                stop = HarvestStop(cause=StopCause.MAX_RESULTS)
                break
        if unread:
            gathered.warnings.add(f"incomplete:place_pages:{unread}")
            if stop.block is None and stop.cause is None:
                stop = HarvestStop(cause=StopCause.BUDGET)  # cut short: no end of the list
        self._note_failed(gathered, failed)
        if closed is not None:
            raise closed
        return stop

    async def _read_chunk(
        self, session: BrowserSession, chunk: Sequence[str], plan: HarvestPlan
    ) -> list[Outcome]:
        """Read one chunk in parallel; ``FormatChanged`` leaves the task group bare."""
        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(self._read(session, link, plan)) for link in chunk]
        except BaseExceptionGroup as exc:
            changed = _format_changed(exc)
            if changed is None:
                raise  # a programmer error, or a cancelled group: nothing to unwrap
            raise changed from exc
        return [task.result() for task in tasks]

    @staticmethod
    def _note_failed(gathered: Gathered, failed: int) -> None:
        if failed:
            gathered.warnings.add(f"place_page_failed:{failed}")

    async def _read(self, session: BrowserSession, link: str, plan: HarvestPlan) -> Outcome:
        for _ in range(PAGE_ATTEMPTS):
            if self._deps.clock.now() >= plan.deadline:
                return _UNREAD
            await self._deps.rate_limiter.acquire(TARGET_GOOGLE_DETAIL)
            try:
                page = await session.new_page()
                try:
                    outcome = await self._read_page(page, link, plan)
                finally:
                    await session.close_page(page)
            except PageClosedError as exc:
                # Returned, not raised: a raised one would cancel the sibling reads of the chunk.
                return _Closed(exc)
            if not isinstance(outcome, _Failed):
                return outcome
        return _FAILED

    async def _read_page(
        self, page: MapsPage, link: str, plan: HarvestPlan
    ) -> Place | BlockSignal | _Failed | _Unread:
        clock = self._deps.clock
        url = with_language(on_origin(link, self._origin), plan.language)
        limit_s = self._deps.tuning.nav_timeout_s
        left = seconds_left(clock, wait_end(clock, limit_s, plan.deadline))
        if left <= 0:
            return _UNREAD
        try:
            status = await page.goto(url, timeout_s=left)
        except NavigationError:
            return _UNREAD if clock.now() >= plan.deadline else _FAILED
        verdict = await page_verdict(page, status)
        if verdict is not None:
            return make_signal(verdict.kind, TARGET_GOOGLE_DETAIL, verdict.detail, self._deps.clock)
        state = await self._reader.read(page, whole=True, deadline=plan.deadline)
        if state is None:
            return _UNREAD if clock.now() >= plan.deadline else _FAILED
        parsed = await asyncio.to_thread(
            self._deps.parser.parse_place, state, source=PlaceSource.PLACE_STATE
        )
        if not parsed.places:
            return _FAILED
        return parsed.places[0].model_copy(update={"maps_url": clean_place_link(url)})
