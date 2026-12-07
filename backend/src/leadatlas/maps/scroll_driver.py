"""Drives the result feed: scroll, settle, drain captured batches (02-maps.md §4.3, §4.4 N)."""

import asyncio
from datetime import datetime, timedelta

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    BlockKind,
    BlockSignal,
    CellQuery,
    PlaceSource,
)
from leadatlas.maps.browser import MapsPage
from leadatlas.maps.capture import BODY_UNAVAILABLE, ResponseCapture
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.page_reader import FeedMetrics, read_metrics, seconds_left
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.scroll import ScrollAnomaly, ScrollState
from leadatlas.maps.signals import classify_http, classify_page, make_signal
from leadatlas.maps.transport import TransportResponse
from leadatlas.maps.tuning import SCROLL_SETTLE_POLL_S


class ScrollDriver:
    """Runs one scroll loop on a search page."""

    def __init__(self, deps: MapsDeps) -> None:
        self._deps = deps

    async def run(
        self,
        page: MapsPage,
        capture: ResponseCapture | None,
        gathered: Gathered,
        query: CellQuery,
        deadline: datetime,
    ) -> tuple[StopCause, BlockSignal | None]:
        """Scroll until a stop rule of 02 §4.3 fires; return the cause and any block."""
        # Read once before scrolling: whether the feed ever showed a card decides step 8.
        first = await read_metrics(page, scroll=False)
        state = ScrollState(self._deps.tuning, deadline, cards_seen=first.cards > 0)
        cause, block = await self._loop(page, capture, gathered, query, state)
        if state.failed_reads:
            # A reading that could not observe the feed is no block (02 §4.3 step 8), but a
            # natural end reached over failed readings must not look like a clean one.
            gathered.warnings.add(f"feed_read_failed:{state.failed_reads}")
        return cause, block

    async def _loop(
        self,
        page: MapsPage,
        capture: ResponseCapture | None,
        gathered: Gathered,
        query: CellQuery,
        state: ScrollState,
    ) -> tuple[StopCause, BlockSignal | None]:
        clock = self._deps.clock
        first_drain = True
        while True:
            cause = state.before(clock.now())
            if cause is not None:
                return cause, None
            await read_metrics(page, scroll=True)
            metrics = await self._settle(page, state)
            stop = state.after(metrics)
            verdict = classify_page(metrics.url, None, None)
            if verdict is not None:
                return StopCause.BLOCK, self._signal(verdict.kind, verdict.detail)
            no_new = None
            if capture is not None:
                block, counts = await self.drain(capture, gathered, preload=first_drain)
                first_drain = False
                if block is not None:
                    return StopCause.BLOCK, block
                no_new = state.batches(counts)
            if stop is ScrollAnomaly.FEED_WITHOUT_CARDS:
                return StopCause.BLOCK, self._signal(BlockKind.EMPTY_ANOMALY, stop.value)
            final = stop or no_new  # 02 §4.3 order: steps 3 to 5 before the result budget
            if final is not None:
                return final, None
            if query.max_results is not None and len(gathered) >= query.max_results:
                return StopCause.MAX_RESULTS, None
            if state.unchanged > 0:
                await clock.sleep(state.take_backoff())

    async def _settle(self, page: MapsPage, state: ScrollState) -> FeedMetrics:
        """Poll every 250 ms, up to ``maps_scroll_settle_ms`` on the clock, until the feed grows."""
        clock = self._deps.clock
        end = clock.now() + timedelta(seconds=self._deps.tuning.scroll_settle_ms / 1000)
        metrics = await read_metrics(page, scroll=False)
        while not state.grew(metrics):
            left = seconds_left(clock, end)
            if left <= 0:
                break
            await clock.sleep(min(SCROLL_SETTLE_POLL_S, left))
            metrics = await read_metrics(page, scroll=False)
        return metrics

    async def drain(
        self, capture: ResponseCapture, gathered: Gathered, *, preload: bool = False
    ) -> tuple[BlockSignal | None, list[int]]:
        """Classify and parse every captured response; return a block and new keys per batch.

        With ``preload`` (the first drain of a search) a response that repeats the state blob
        is the page's own first result page, fetched while loading: it is skipped there.
        """
        counts: list[int] = []
        for item in await capture.drain():
            if item.body is None:
                gathered.warnings.add(BODY_UNAVAILABLE)
                continue
            verdict = classify_http(TransportResponse(item.status, item.url, None, item.body))
            if verdict is not None:
                return self._signal(verdict.kind, verdict.detail), counts
            parsed = await asyncio.to_thread(
                self._deps.parser.parse_search, item.body, source=PlaceSource.SEARCH_XHR
            )
            if preload and gathered.is_preload(parsed):
                continue  # already counted as the state blob: not another page
            counts.append(gathered.add_parsed(parsed))
        return None, counts

    def _signal(self, kind: BlockKind, detail: str) -> BlockSignal:
        return make_signal(kind, TARGET_GOOGLE_SEARCH, detail, self._deps.clock)
