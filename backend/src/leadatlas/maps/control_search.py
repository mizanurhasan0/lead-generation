"""The control search of 02 §8.4 in the browser: page 0 of the last good query in a new page."""

import asyncio
from datetime import datetime

from leadatlas.domain import TARGET_GOOGLE_SEARCH, CellQuery
from leadatlas.maps.browser import BudgetSpentError, MapsPage
from leadatlas.maps.browser_manager import BrowserSession
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.empty_guard import ControlOutcome
from leadatlas.maps.navigation import NavFailure, goto_with_retry
from leadatlas.maps.page_reader import StateReader, page_verdict, seconds_left
from leadatlas.maps.signals import make_signal
from leadatlas.maps.urls import maps_search_url


class BrowserControlSearch:
    """Runs control searches for one browser collector."""

    def __init__(self, deps: MapsDeps, reader: StateReader, origin: str) -> None:
        self._deps = deps
        self._reader = reader
        self._origin = origin

    async def run(
        self, session: BrowserSession, good: CellQuery, deadline: datetime
    ) -> ControlOutcome:
        """Acquire the limiter and load ``good`` once more.

        ``BudgetSpentError`` when the collect budget ends first: that is no verdict.
        """
        await self._deps.rate_limiter.acquire(TARGET_GOOGLE_SEARCH)
        page = await session.new_page()
        try:
            return await self._load(page, good, deadline)
        finally:
            await session.close_page(page)

    async def _load(self, page: MapsPage, good: CellQuery, deadline: datetime) -> ControlOutcome:
        clock = self._deps.clock
        language, _ = self._deps.tuning.effective_language(good.language)
        url = maps_search_url(good, language=language, origin=self._origin)
        status = await goto_with_retry(
            page,
            url,
            clock=clock,
            timeout_s=self._deps.tuning.nav_timeout_s,
            deadline=deadline,
        )
        if isinstance(status, NavFailure):
            return 0, make_signal(status.kind, TARGET_GOOGLE_SEARCH, status.detail, clock)
        verdict = await page_verdict(page, status)
        if verdict is not None:
            return 0, make_signal(verdict.kind, TARGET_GOOGLE_SEARCH, verdict.detail, clock)
        state = await self._reader.read(page, whole=False, deadline=deadline)
        if state is None:
            if seconds_left(clock, deadline) <= 0:
                raise BudgetSpentError  # the control never loaded: it proves nothing
            return 0, None
        parsed = await asyncio.to_thread(self._deps.parser.parse_search, state)
        return parsed.raw_count, None
