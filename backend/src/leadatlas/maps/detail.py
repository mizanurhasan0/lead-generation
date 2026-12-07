"""``GoogleDetailEnricher``: fill a place's missing phone, website or hours (02-maps.md §6).

Strategy P (one small preview request) is UNVERIFIED and off unless the setting
``maps_detail_preview_enabled`` is on; strategy Q reads the place page's state blob in a pooled
browser page when ``maps_detail_allow_place_page``. A candidate record fills nothing unless it
is provably the same place (02 §6.3). A block is returned, never raised, and never counted by
the kill switch (the shared breaker counts it once).
"""

import asyncio

from leadatlas.domain import (
    TARGET_GOOGLE_DETAIL,
    BlockKind,
    BlockSignal,
    DetailResult,
    FormatChanged,
    ParseResult,
    Place,
    PlaceSource,
)
from leadatlas.maps.browser import MapsPage
from leadatlas.maps.browser_manager import BrowserManager
from leadatlas.maps.consent import ConsentHandler, ConsentOutcome
from leadatlas.maps.deps import MapsDeps
from leadatlas.maps.detail_rules import (
    choose_candidate,
    merge_fields,
    name_only_alike,
    wanted_fields,
)
from leadatlas.maps.kill_switch import Admission, KillSwitch
from leadatlas.maps.navigation import NavFailure, goto_with_retry
from leadatlas.maps.page_reader import StateReader, page_verdict
from leadatlas.maps.preview import PREVIEW_PATH, PreviewPb
from leadatlas.maps.retry import Refused, Request, send_with_retries
from leadatlas.maps.signals import is_prefixed, make_signal
from leadatlas.maps.transport import GoogleTransport
from leadatlas.maps.urls import GOOGLE_ORIGIN, on_origin, with_language

STRATEGY_FAILED = "detail:strategy_failed"
IDENTITY_MISMATCH = "detail:identity_mismatch"
AMBIGUOUS_CANDIDATES = "detail:ambiguous_candidates"

type Fetched = ParseResult | BlockSignal | None
"""A parsed candidate payload, a block, or ``None`` for a strategy failure."""


class GoogleDetailEnricher:
    """``DetailEnricher`` over strategies P and Q; see the module docstring."""

    def __init__(
        self,
        deps: MapsDeps,
        transport: GoogleTransport,
        browsers: BrowserManager | None,
        *,
        origin: str = GOOGLE_ORIGIN,
    ) -> None:
        self._deps = deps
        self._tuning = deps.tuning
        self._transport = transport
        self._browsers = browsers
        self._origin = origin
        self._reader = StateReader(deps.clock, deps.tuning)
        self._consent = ConsentHandler(deps.clock)
        self.kill_switch = KillSwitch(
            deps.clock,
            threshold=deps.tuning.detail_kill_threshold,
            cooldown_s=deps.tuning.detail_kill_cooldown_s,
        )

    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        """Fill the needed, still-unknown detail fields of ``place`` (02 §6.2)."""
        wanted = wanted_fields(place, needed)
        if not wanted:
            return DetailResult(place=place)
        low, high = self._tuning.detail_jitter_ms
        await self._deps.clock.sleep(self._deps.rng.uniform(low, high) / 1000)
        language, warnings = self._tuning.effective_language("en")
        data_id, browsers, link = place.ids.data_id, self._browsers, place.maps_url
        admission = await self._use_preview() if data_id is not None else None
        if data_id is not None and admission is not None:
            return await self._preview_call(place, wanted, data_id, admission)
        if browsers is not None and link is not None and self._tuning.detail_allow_place_page:
            fetched = await self._place_page(place, browsers, link, language)
            if isinstance(fetched, BlockSignal):
                return DetailResult(place=place, block=fetched, warnings=warnings)
            return await self._finish(place, wanted, fetched, PlaceSource.PLACE_STATE, None)
        return DetailResult(place=place, warnings=warnings)

    async def _preview_call(
        self, place: Place, wanted: frozenset[str], data_id: str, admission: Admission
    ) -> DetailResult:
        """One call of strategy P; a call that ends without a verdict frees the probe slot."""
        language, warnings = self._tuning.effective_language("en")
        try:
            fetched = await self._preview(place, data_id, language)
            if isinstance(fetched, BlockSignal):
                await self.kill_switch.release(admission)
                return DetailResult(place=place, block=fetched, warnings=warnings)
            return await self._finish(place, wanted, fetched, PlaceSource.DETAIL_RPC, admission)
        finally:
            # The paths above record the verdict first and free the slot with it, so this is a
            # no-op after them. It matters for a cancellation or any other exception: without
            # it the one probe the kill switch lets through would stay "in progress" for good.
            # Only the probe's own call frees the slot (``Admission.probe``).
            await self.kill_switch.release(admission)

    async def _finish(
        self,
        place: Place,
        wanted: frozenset[str],
        fetched: ParseResult | None,
        source: PlaceSource,
        admission: Admission | None,
    ) -> DetailResult:
        """Identity check and merge; ``admission`` is set for strategy P only."""
        if fetched is None or not fetched.places:
            await self._p_outcome(admission, ok=False)
            return DetailResult(place=place, warnings=(STRATEGY_FAILED,))
        hits = dict(fetched.fallback_hits)
        candidate = choose_candidate(place, fetched.places)
        if candidate is None:
            await self._p_outcome(admission, ok=False)
            alike = sum(1 for c in fetched.places if name_only_alike(place, c))
            code = AMBIGUOUS_CANDIDATES if alike > 1 else IDENTITY_MISMATCH
            return DetailResult(place=place, warnings=(code,), fallback_hits=hits)
        await self._p_outcome(admission, ok=True)
        fills = merge_fields(place, candidate, wanted)
        if not fills:
            return DetailResult(place=place, fallback_hits=hits)
        update: dict[str, object] = {
            **fills,
            "source": source,
            "fetched_at": self._deps.clock.now(),
        }
        merged = place.model_copy(update=update)
        return DetailResult(place=merged, filled=frozenset(fills), fallback_hits=hits)

    async def _p_outcome(self, admission: Admission | None, *, ok: bool) -> None:
        """Feed strategy P's kill switch: a success, or a strategy failure (P calls only)."""
        if admission is None:
            return
        if ok:
            await self.kill_switch.success(admission)
        else:
            await self.kill_switch.failure(admission)

    async def _use_preview(self) -> Admission | None:
        if not self._tuning.detail_preview_enabled:
            return None
        return await self.kill_switch.allow()

    async def _preview(self, place: Place, data_id: str, language: str) -> Fetched:
        """Strategy P: one preview request through the fast transport."""
        pb = PreviewPb(data_id, place.location, place.ids.place_id).render()
        params = {"hl": language, "pb": pb}
        if place.address.country_code is not None:
            params["gl"] = place.address.country_code.lower()
        proxy = self._deps.proxy_pool.acquire(f"detail:{place.ids.dedup_key()}")
        request = Request(
            self._origin + PREVIEW_PATH,
            params,
            self._tuning.detail_timeout_s,
            TARGET_GOOGLE_DETAIL,
            proxy,
        )
        answer = await send_with_retries(self._deps, self._transport, request)
        if proxy is not None:
            self._deps.proxy_pool.report(proxy, ok=not isinstance(answer, BlockSignal | Refused))
        if isinstance(answer, Refused):
            # A 200 that is neither JSON nor a block page is a strategy failure (02 §6.4).
            return None if answer.verdict.detail == "not_json" else answer.signal
        if isinstance(answer, BlockSignal):
            return answer
        if not is_prefixed(answer.body):
            return None
        try:
            return await asyncio.to_thread(
                self._deps.parser.parse_place, answer.body, source=PlaceSource.DETAIL_RPC
            )
        except FormatChanged:
            return None  # the preview template is UNVERIFIED: a strategy failure, not a stop

    async def _place_page(
        self, place: Place, browsers: BrowserManager, link: str, language: str
    ) -> Fetched:
        """Strategy Q: open the listing in a pooled browser page and read its state blob."""
        url = with_language(on_origin(link, self._origin), language)
        proxy = self._deps.proxy_pool.acquire(f"detail:{place.ids.dedup_key()}")
        async with browsers.session(proxy=proxy, purpose="place") as session:
            page = await session.new_page()
            status = await goto_with_retry(
                page, url, clock=self._deps.clock, timeout_s=self._tuning.nav_timeout_s
            )
            if isinstance(status, NavFailure):
                session.retire()
                return self._signal(status.kind, status.detail)
            block = await self._page_block(page, status)
            if block is not None:
                session.retire()
                if proxy is not None:
                    self._deps.proxy_pool.report(proxy, ok=False)
                return block
            state = await self._reader.read(page, whole=True)
        if state is None:
            return None
        return await asyncio.to_thread(
            self._deps.parser.parse_place, state, source=PlaceSource.PLACE_STATE
        )

    async def _page_block(self, page: MapsPage, status: int | None) -> BlockSignal | None:
        verdict = await page_verdict(page, status)
        if verdict is not None and verdict.kind is not BlockKind.CONSENT_WALL:
            return self._signal(verdict.kind, verdict.detail)
        if await self._consent.handle(page) is ConsentOutcome.WALL:
            return self._signal(BlockKind.CONSENT_WALL, "consent_unresolved")
        return None

    def _signal(self, kind: BlockKind, detail: str) -> BlockSignal:
        return make_signal(kind, TARGET_GOOGLE_DETAIL, detail, self._deps.clock)
