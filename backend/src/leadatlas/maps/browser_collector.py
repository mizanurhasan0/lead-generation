"""``BrowserCollector``: one Maps search in headed Chrome (02-maps.md section 4).

Direct navigation to ``/maps/search/<kw>/@lat,lng,zoomz?hl=en``, consent rejected if shown,
then the first 20 records from the state blob and the rest from the captured scroll responses
(branch N, ADR-0004) or from place pages (branch D, ``links``). A limited view (02 §9) is a
warning only: the places are returned and nothing is relaunched, so a search never touches the
contexts of searches running beside it. Cancellation closes the page and the context;
``CancelledError`` is never swallowed.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    BlockKind,
    BlockSignal,
    CellQuery,
    CollectMode,
    CollectResult,
    PlaceSource,
)
from leadatlas.maps.browser import BudgetSpentError, MapsPage, PageClosedError
from leadatlas.maps.browser_manager import BrowserManager, BrowserSession
from leadatlas.maps.capture import ResponseCapture
from leadatlas.maps.consent import ConsentHandler, ConsentOutcome
from leadatlas.maps.control_search import BrowserControlSearch
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.empty_guard import ControlOutcome, EmptyGuard
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.harvest import HarvestPlan, PlaceHarvest, clean_place_link
from leadatlas.maps.navigation import NavFailure, goto_with_retry
from leadatlas.maps.page_reader import (
    FeedKind,
    StateReader,
    page_verdict,
    read_metrics,
    seconds_left,
    wait_for_feed,
)
from leadatlas.maps.page_scripts import LINK_HARVEST
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.scroll_driver import ScrollDriver
from leadatlas.maps.signals import make_signal
from leadatlas.maps.tuning import CONSENT_LEAVE_WAIT_S, INFLIGHT_WAIT_S
from leadatlas.maps.urls import GOOGLE_ORIGIN, is_search_page, maps_search_url


@dataclass(slots=True)
class _Run:
    session: BrowserSession
    query: CellQuery
    url: str
    language: str
    gathered: Gathered
    deadline: datetime
    reloaded: bool = field(default=False)


class BrowserCollector:
    """``PlaceCollector`` for ``CollectMode.DETAILED``."""

    mode: CollectMode = CollectMode.DETAILED

    def __init__(
        self, deps: MapsDeps, browsers: BrowserManager, *, origin: str = GOOGLE_ORIGIN
    ) -> None:
        self._deps = deps
        self._tuning = deps.tuning
        self._browsers = browsers
        self._origin = origin
        self._consent = ConsentHandler(deps.clock)
        self._reader = StateReader(deps.clock, deps.tuning)
        self._scroll = ScrollDriver(deps)
        self._harvest = PlaceHarvest(deps, self._reader, origin)
        self._control = BrowserControlSearch(deps, self._reader, origin)
        self._guard = EmptyGuard(
            limit=deps.tuning.empty_streak_limit, clock=deps.clock, target=TARGET_GOOGLE_SEARCH
        )

    async def collect(self, query: CellQuery) -> CollectResult:
        """Run one search and return what it gathered (02 §4.2); a limited view only warns."""
        clock = self._deps.clock
        language, warnings = self._tuning.effective_language(query.language)
        url = maps_search_url(query, language=language, origin=self._origin)
        proxy = self._deps.proxy_pool.acquire(query.cell.id)
        gathered = Gathered(warnings)
        deadline = clock.now() + timedelta(seconds=self._tuning.collect_budget_s)
        try:
            async with self._browsers.session(proxy=proxy) as session:
                run = _Run(session, query, url, language, gathered, deadline)
                cause, block = await self._search(run)
                if block is not None:
                    session.retire()
        except PageClosedError:
            # 02 §4.7: the context was closed under us (an abort). Keep what was gathered.
            gathered.warnings.add("cancelled")
            cause, block = StopCause.CANCELLED, None
            return gathered.result(query, cause, block, self._tuning)
        if proxy is not None:
            # Not reached on an abort: a search closed under us never put its proxy to the test.
            self._deps.proxy_pool.report(proxy, ok=block is None)
        return gathered.result(query, cause, block, self._tuning)

    async def _search(self, run: _Run) -> tuple[StopCause, BlockSignal | None]:
        page = await run.session.new_page()
        capture = None
        if self._tuning.scroll_data_source == "network":
            capture = ResponseCapture(max_chars=self._tuning.max_payload_chars, origin=self._origin)
            page.on_request(capture.on_request)
            page.on_request_failed(capture.on_request_failed)
            page.on_response(capture.on_response)
        try:
            try:
                cause, block = await self._drive(run, page, capture)
            except BudgetSpentError:
                cause, block = StopCause.BUDGET, None
            if capture is not None and block is None:
                await capture.wait_inflight(self._deps.clock, INFLIGHT_WAIT_S)
                late, _ = await self._scroll.drain(capture, run.gathered)
                if late is not None:
                    return StopCause.BLOCK, late
            return cause, block
        finally:
            if capture is not None:
                await capture.aclose()

    async def _drive(
        self, run: _Run, page: MapsPage, capture: ResponseCapture | None
    ) -> tuple[StopCause, BlockSignal | None]:
        """Steps 2 to 9 of 02 §4.2; the collect budget bounds every wait on the way."""
        landed = await self._land(run, page)
        if isinstance(landed, tuple):
            return landed
        if landed is FeedKind.PLACE:
            return await self._single_place(run, page)
        if landed is FeedKind.FEED:
            return await self._scroll_and_harvest(run, page, capture)
        if self._budget_spent(run):
            # Nothing showed before the budget ended: that says nothing about the cell.
            return StopCause.BUDGET, None
        return await self._no_feed(run, page)

    async def _land(
        self, run: _Run, page: MapsPage
    ) -> tuple[StopCause, BlockSignal | None] | FeedKind:
        """Steps 2 to 5: navigate, enter (consent), wait for the feed, a redirect, or nothing."""
        status = await self._goto(run, page, run.url)
        if isinstance(status, BlockSignal):
            return StopCause.BLOCK, status
        entered = await self._enter(run, page, status)
        if isinstance(entered, StopCause):
            return entered, None
        if entered is not None:
            return StopCause.BLOCK, entered
        wait = await wait_for_feed(
            page, self._deps.clock, self._tuning, status, deadline=run.deadline
        )
        if wait.verdict is not None:
            return StopCause.BLOCK, self._signal(wait.verdict.kind, wait.verdict.detail)
        return wait.kind

    async def _scroll_and_harvest(
        self, run: _Run, page: MapsPage, capture: ResponseCapture | None
    ) -> tuple[StopCause, BlockSignal | None]:
        """Steps 8 and 9: the state's records, the scroll, and in links mode the place pages."""
        state_block = await self._state_records(run, page)
        if state_block is not None:
            return StopCause.BLOCK, state_block
        cause, block = await self._scroll.run(page, capture, run.gathered, run.query, run.deadline)
        if block is None and self._tuning.scroll_data_source == "links":
            return await self._harvest_links(run, page, cause)
        return cause, block

    async def _harvest_links(
        self, run: _Run, page: MapsPage, cause: StopCause
    ) -> tuple[StopCause, BlockSignal | None]:
        """02 §4.4 branch D after the scroll; skipped once the result budget is met."""
        if cause is StopCause.MAX_RESULTS:
            return cause, None
        links = await page.evaluate(LINK_HARVEST)
        hrefs = [x for x in links if isinstance(x, str)] if isinstance(links, list) else []
        plan = HarvestPlan(run.language, run.deadline, run.query.max_results)
        stop = await self._harvest.run(run.session, hrefs, run.gathered, plan)
        final = stop.cause or (StopCause.BLOCK if stop.block is not None else cause)
        return final, stop.block

    async def _goto(self, run: _Run, page: MapsPage, url: str) -> int | BlockSignal | None:
        """Navigate within the collect budget; ``BudgetSpentError`` ends the search."""
        status = await goto_with_retry(
            page,
            url,
            clock=self._deps.clock,
            timeout_s=self._tuning.nav_timeout_s,
            deadline=run.deadline,
        )
        if isinstance(status, NavFailure):
            return self._signal(status.kind, status.detail)
        return status

    async def _enter(
        self, run: _Run, page: MapsPage, status: int | None
    ) -> StopCause | BlockSignal | None:
        """Steps 3 and 4: classify the landed page, then handle consent (02 §7).

        A consent wait the budget cut short is incomplete, never a block (README)."""
        verdict = await page_verdict(page, status)
        if verdict is not None and verdict.kind is not BlockKind.CONSENT_WALL:
            return self._signal(verdict.kind, verdict.detail)
        wait_s = min(CONSENT_LEAVE_WAIT_S, seconds_left(self._deps.clock, run.deadline))
        outcome = await self._consent.handle(page, wait_s=wait_s)
        if outcome is ConsentOutcome.WALL:
            if self._budget_spent(run):
                return StopCause.BUDGET
            return self._signal(BlockKind.CONSENT_WALL, "consent_unresolved")
        if outcome is ConsentOutcome.DISMISSED:
            if not is_search_page(page.url):
                again = await self._goto(run, page, run.url)
                if isinstance(again, BlockSignal):
                    return again
            if (await self._consent.probe(page)).present:
                return self._signal(BlockKind.CONSENT_WALL, "consent_repeated")
        return None

    async def _single_place(
        self, run: _Run, page: MapsPage
    ) -> tuple[StopCause, BlockSignal | None]:
        state = await self._reader.read(page, whole=True, deadline=run.deadline)
        if state is None:
            return self._state_missing(run)
        parsed = await asyncio.to_thread(
            self._deps.parser.parse_place, state, source=PlaceSource.PLACE_STATE
        )
        link = clean_place_link(page.url)
        places = tuple(p.model_copy(update={"maps_url": link}) for p in parsed.places)
        run.gathered.add_parsed(parsed.model_copy(update={"places": places}))
        return StopCause.SINGLE_PLACE, None

    async def _no_feed(self, run: _Run, page: MapsPage) -> tuple[StopCause, BlockSignal | None]:
        """Step 7: no feed and no redirect; a readable state means a clean empty (02 §8.4)."""
        state = await self._reader.read(page, whole=False, deadline=run.deadline)
        if state is None:
            return self._state_missing(run)
        parsed = await asyncio.to_thread(
            self._deps.parser.parse_search, state, source=PlaceSource.SEARCH_STATE
        )
        run.gathered.add_parsed(parsed)
        if parsed.places:
            await self._guard.record_page0(run.query, len(parsed.places))
            return StopCause.EMPTY_PAGE, None

        async def control(good: CellQuery) -> ControlOutcome:
            return await self._control.run(run.session, good, run.deadline)

        judged = await self._guard.judge_empty(control)
        run.gathered.warnings.update(judged.warnings)
        return (StopCause.BLOCK, judged.block) if judged.block else (StopCause.EMPTY_PAGE, None)

    async def _state_records(self, run: _Run, page: MapsPage) -> BlockSignal | None:
        """Step 8: the first records from the state blob; one reload when it is anemic."""
        while True:
            state = await self._reader.read(page, whole=False, deadline=run.deadline)
            if state is None:
                return None
            parsed = await asyncio.to_thread(
                self._deps.parser.parse_search, state, source=PlaceSource.SEARCH_STATE
            )
            run.gathered.add_state(parsed)
            if parsed.places:
                await self._guard.record_page0(run.query, len(parsed.places))
                return None
            # "While the feed shows cards" is judged now, not when the feed first appeared: its
            # cards can still have been rendering at that moment.
            if run.reloaded or (await read_metrics(page, scroll=False)).cards == 0:
                return None
            run.reloaded = True  # keyed on the URL we built, never on page.url (02 §14)
            reloaded = await self._goto(run, page, run.url)
            if isinstance(reloaded, BlockSignal):
                return reloaded
            verdict = await page_verdict(page, reloaded)
            if verdict is not None:  # a 429 or captcha can be served at the very same URL
                return self._signal(verdict.kind, verdict.detail)

    def _budget_spent(self, run: _Run) -> bool:
        """Whether the collect budget (``maps_collect_budget_s``) is over."""
        return seconds_left(self._deps.clock, run.deadline) <= 0

    def _state_missing(self, run: _Run) -> tuple[StopCause, BlockSignal | None]:
        """No state within the wait. The budget ending proves nothing about the page (an
        incomplete search); otherwise the page never loaded (02 §8.2 ``page_not_loaded``)."""
        if self._budget_spent(run):
            return StopCause.BUDGET, None
        return StopCause.BLOCK, self._signal(BlockKind.EMPTY_ANOMALY, "page_not_loaded")

    def _signal(self, kind: BlockKind, detail: str) -> BlockSignal:
        return make_signal(kind, TARGET_GOOGLE_SEARCH, detail, self._deps.clock)
