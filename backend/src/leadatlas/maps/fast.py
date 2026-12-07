"""``FastCollector``: paged fast-search requests without a browser (02-maps.md section 3).

One request per page of ``fast_page_size`` results (pb ``7i``), the offset in pb ``8i``. The
orchestrator acquired the limiter for page 0; every further page and every retry acquires it
here. Remote conditions come back in ``CollectResult.block``; only the parser raises
(``FormatChanged``).
"""

import asyncio
from dataclasses import dataclass

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    BlockKind,
    BlockSignal,
    CellQuery,
    CollectMode,
    CollectResult,
    ParseResult,
    PlaceSource,
    Proxy,
)
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.empty_guard import ControlOutcome, EmptyGuard
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.parser_types import ParserLimits
from leadatlas.maps.pb import SearchPb
from leadatlas.maps.retry import Refused, Request, send_with_retries
from leadatlas.maps.saturation import StopCause
from leadatlas.maps.signals import EmptyShape, empty_shape, make_signal
from leadatlas.maps.transport import GoogleTransport, TransportResponse
from leadatlas.maps.urls import GOOGLE_ORIGIN, SEARCH_PATH, fast_search_params

DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class _Search:
    query: CellQuery
    language: str
    proxy: Proxy | None


class FastCollector:
    """``PlaceCollector`` for ``CollectMode.FAST``."""

    mode: CollectMode = CollectMode.FAST

    def __init__(
        self, deps: MapsDeps, transport: GoogleTransport, *, origin: str = GOOGLE_ORIGIN
    ) -> None:
        self._deps = deps
        self._tuning = deps.tuning
        self._transport = transport
        self._url = origin + SEARCH_PATH
        self._limits = ParserLimits(max_payload_chars=deps.tuning.max_payload_chars)
        self._guard = EmptyGuard(
            limit=deps.tuning.empty_streak_limit, clock=deps.clock, target=TARGET_GOOGLE_SEARCH
        )

    @property
    def disabled_reason(self) -> str | None:
        """``"disabled"`` when ``maps_fast_enabled`` is false, else ``None``."""
        return None if self._tuning.fast_enabled else DISABLED

    async def collect(self, query: CellQuery) -> CollectResult:
        """Page through one search until a stop rule of 02 §3.3 fires."""
        if self.disabled_reason is not None:
            signal = self._signal(BlockKind.BOT_WALL, DISABLED)
            return CollectResult(
                places=(),
                saturated=False,
                pages_fetched=0,
                block=signal,
                warnings=("fast:disabled",),
            )
        language, warnings = self._tuning.effective_language(query.language)
        proxy = self._deps.proxy_pool.acquire(query.cell.id)
        gathered = Gathered(warnings)
        cause, block = await self._pages(_Search(query, language, proxy), gathered)
        if proxy is not None:
            self._deps.proxy_pool.report(proxy, ok=block is None)
        return gathered.result(query, cause, block, self._tuning)

    async def _pages(
        self, search: _Search, gathered: Gathered
    ) -> tuple[StopCause, BlockSignal | None]:
        page = 0
        while True:
            if page > 0:
                await self._deps.rate_limiter.acquire(TARGET_GOOGLE_SEARCH)
            answer = await self._page(search, page)
            if isinstance(answer, BlockSignal):
                return StopCause.BLOCK, answer
            result = await asyncio.to_thread(
                self._deps.parser.parse_search, answer.body, source=PlaceSource.FAST_SEARCH
            )
            new = gathered.add_parsed(result)
            if page == 0:
                block = await self._check_page0(search, answer, result, gathered)
                if block is not None:
                    return StopCause.BLOCK, block
            cause = self._stop_rule(search.query, len(gathered), result.raw_count, new, page)
            if cause is not None:
                return cause, None
            page += 1

    def _stop_rule(
        self, query: CellQuery, unique: int, raw_count: int, new: int, page: int
    ) -> StopCause | None:
        """Stop rules 2..6 of 02 §3.3, in order."""
        if query.max_results is not None and unique >= query.max_results:
            return StopCause.MAX_RESULTS
        if raw_count == 0:
            return StopCause.EMPTY_PAGE
        if raw_count < self._tuning.fast_page_size:
            return StopCause.SHORT_PAGE
        if new == 0:
            return StopCause.NO_NEW
        if page + 1 >= self._tuning.fast_max_pages:
            return StopCause.PAGE_CAP
        return None

    async def _check_page0(
        self, search: _Search, answer: TransportResponse, result: ParseResult, gathered: Gathered
    ) -> BlockSignal | None:
        """The empty-result check of 02 §8.4 on page 0."""
        if result.raw_count > 0:
            await self._guard.record_page0(search.query, result.raw_count)
            return None
        if empty_shape(answer.body, self._limits) is EmptyShape.ANOMALY:
            return self._signal(BlockKind.EMPTY_ANOMALY, EmptyShape.ANOMALY.value)

        async def control(good: CellQuery) -> ControlOutcome:
            await self._deps.rate_limiter.acquire(TARGET_GOOGLE_SEARCH)
            language, _ = self._tuning.effective_language(good.language)
            reply = await self._page(_Search(good, language, search.proxy), 0)
            if isinstance(reply, BlockSignal):
                return 0, reply
            parsed = await asyncio.to_thread(self._deps.parser.parse_search, reply.body)
            return parsed.raw_count, None

        judged = await self._guard.judge_empty(control)
        gathered.warnings.update(judged.warnings)
        return judged.block

    async def _page(self, search: _Search, page: int) -> TransportResponse | BlockSignal:
        """One page with up to two retries on a transport error or 5xx; a block otherwise."""
        tuning = self._tuning
        query = search.query
        pb = SearchPb(
            center=query.cell.center,
            zoom=query.cell.zoom,
            page_size=tuning.fast_page_size,
            offset=page * tuning.fast_page_size,
        ).render()
        params = fast_search_params(
            query.keyword, pb=pb, language=search.language, country_code=query.country_code
        )
        request = Request(
            self._url, params, tuning.fast_timeout_s, TARGET_GOOGLE_SEARCH, search.proxy
        )
        answer = await send_with_retries(self._deps, self._transport, request)
        return answer.signal if isinstance(answer, Refused) else answer

    def _signal(self, kind: BlockKind, detail: str) -> BlockSignal:
        return make_signal(kind, TARGET_GOOGLE_SEARCH, detail, self._deps.clock)
