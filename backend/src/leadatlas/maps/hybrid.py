"""``HybridCollector``: fast first, the browser only for transport-level refusals (02 §5).

``CAPTCHA``, ``UNUSUAL_TRAFFIC`` and ``HTTP_429`` refuse our address, not the transport, so they
are returned without opening a browser: that would deepen the block. The detail phase is the
orchestrator's, not this class's.
"""

import asyncio
from datetime import datetime, timedelta

from leadatlas.domain import (
    TARGET_GOOGLE_SEARCH,
    BlockKind,
    CellQuery,
    Clock,
    CollectMode,
    CollectResult,
    FormatChanged,
    PlaceCollector,
    RateLimiter,
)
from leadatlas.maps.fast import FastCollector
from leadatlas.maps.gathered import Gathered
from leadatlas.maps.kill_switch import Admission
from leadatlas.maps.tuning import FORMAT_CHANGED_SWITCH_S, MapsTuning

ADDRESS_BLOCKS = frozenset({BlockKind.CAPTCHA, BlockKind.UNUSUAL_TRAFFIC, BlockKind.HTTP_429})
"""Refusals of our address: never retried through the browser (02 §5 step 4)."""
SWITCH_OPEN = "switch_open"


class FastSwitch:
    """Skips fast mode after repeated failures; one probe after the off period (02 §5 step 7)."""

    def __init__(self, clock: Clock, tuning: MapsTuning) -> None:
        self._clock = clock
        self._tuning = tuning
        self._lock = asyncio.Lock()
        self._failures = 0
        self._open_until: datetime | None = None
        self._probing = False

    async def allow(self) -> Admission | None:
        """``None`` while fast is switched off; else this search's admission (after the off
        period exactly one search is admitted as the probe)."""
        async with self._lock:
            if self._open_until is None:
                return Admission(probe=False)
            if self._probing or self._clock.now() < self._open_until:
                return None
            self._probing = True
            return Admission(probe=True)

    async def success(self, admission: Admission) -> None:
        """A clean fast search: reset the counter; only the probe closes an open switch."""
        async with self._lock:
            self._failures = 0
            if admission.probe or self._open_until is None:
                self._open_until = None
                self._probing = False

    async def failure(self, admission: Admission) -> None:
        """A counted failure; a failed probe or the n-th failure in a row opens the switch.
        A late non-probe failure while the switch is already open changes nothing."""
        async with self._lock:
            if admission.probe:
                self._open(self._tuning.fast_off_s)
            elif self._open_until is None:
                self._failures += 1
                if self._failures >= self._tuning.fast_off_after_failures:
                    self._open(self._tuning.fast_off_s)

    async def open_for(self, seconds: float) -> None:
        """Open the switch for ``seconds`` (after ``FormatChanged``)."""
        async with self._lock:
            self._open(seconds)

    async def release_probe(self, admission: Admission) -> None:
        """A call that ended without a verdict (an address block, a cancellation, any other
        exception) frees the probe slot, but only if it holds it."""
        if not admission.probe:
            return
        async with self._lock:
            self._probing = False

    def _open(self, seconds: float) -> None:
        self._open_until = self._clock.now() + timedelta(seconds=seconds)
        self._probing = False


class HybridCollector:
    """``PlaceCollector`` for ``CollectMode.HYBRID``."""

    mode: CollectMode = CollectMode.HYBRID

    def __init__(
        self,
        fast: FastCollector,
        browser: PlaceCollector,
        *,
        rate_limiter: RateLimiter,
        clock: Clock,
        tuning: MapsTuning,
    ) -> None:
        self._fast = fast
        self._browser = browser
        self._limiter = rate_limiter
        self._switch = FastSwitch(clock, tuning)

    async def collect(self, query: CellQuery) -> CollectResult:
        """Fast; on a transport-level refusal the browser, merged (02 §5 steps 1-6)."""
        reason = self._fast.disabled_reason
        admission = None if reason is not None else await self._switch.allow()
        if reason is None and admission is None:
            reason = SWITCH_OPEN
        if reason is not None or admission is None:
            result = await self._browser.collect(query)
            return _with_warnings(result, (f"fast:skipped:{reason}",), ())
        try:
            return await self._fast_path(query, admission)
        finally:
            # Every verdict in ``_fast_path`` frees the probe slot itself. This covers the exits
            # that give none (a cancellation, any exception but ``FormatChanged``), so a probe
            # can never stay "in progress" and switch fast off for the rest of the process.
            await self._switch.release_probe(admission)

    async def _fast_path(self, query: CellQuery, admission: Admission) -> CollectResult:
        """Steps 2 to 6 for a search that was allowed to try fast mode."""
        try:
            fast = await self._fast.collect(query)
        except FormatChanged:
            await self._switch.open_for(FORMAT_CHANGED_SWITCH_S)
            await self._limiter.acquire(TARGET_GOOGLE_SEARCH)
            result = await self._browser.collect(query)
            return _with_warnings(result, ("fast:format_changed",), ())
        if fast.block is None:
            await self._switch.success(admission)
            return fast
        if fast.block.kind in ADDRESS_BLOCKS:
            await self._switch.release_probe(admission)
            return fast
        await self._switch.failure(admission)
        await self._limiter.acquire(TARGET_GOOGLE_SEARCH)
        browser = await self._browser.collect(query)
        return _merge(fast, browser)


def _with_warnings(
    result: CollectResult, before: tuple[str, ...], after: tuple[str, ...]
) -> CollectResult:
    return result.model_copy(update={"warnings": (*before, *result.warnings, *after)})


def _merge(fast: CollectResult, browser: CollectResult) -> CollectResult:
    """Union by dedup key, the browser record winning (02 §5 step 6)."""
    gathered = Gathered()
    gathered.add_places(fast.places)
    gathered.add_places(browser.places, replace=True)
    hits = dict(fast.fallback_hits)
    for key, count in browser.fallback_hits.items():
        hits[key] = hits.get(key, 0) + count
    kind = fast.block.kind.value if fast.block is not None else "none"
    return CollectResult(
        places=gathered.places,
        saturated=browser.saturated,
        pages_fetched=fast.pages_fetched + browser.pages_fetched,
        block=browser.block,
        warnings=(*fast.warnings, f"fast:fallback:{kind}", *browser.warnings),
        fallback_hits=hits,
    )
