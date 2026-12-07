"""``BrowserManager``: lazy headed Chrome, a context pool and page lifecycle (02-maps.md §4.6).

Chrome starts on first use, headed (``maps_browser_mode``), and its own ``navigator.userAgent``
must not say ``HeadlessChrome`` (D:S2), else ``ConfigError``. Contexts are kept for their consent
cookies and retired after ``maps_context_max_uses`` searches, ``maps_context_max_age_s``, or at
once after a block. Every page opened through a session is closed when the session ends; the
browser is relaunched after ``maps_browser_max_pages`` pages, when no search or place read is
running (the in-page transport's permanent session does not count as one).
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from leadatlas.domain import Clock, ConfigError, Proxy
from leadatlas.maps.browser import (
    BrowserHandle,
    BrowserLauncher,
    ContextHandle,
    ContextOptions,
    MapsPage,
    PageClosedError,
)
from leadatlas.maps.page_scripts import READ_USER_AGENT
from leadatlas.maps.tuning import MapsTuning

Purpose = Literal["search", "place", "transport"]
HEADLESS_MARKER = "HeadlessChrome"


@dataclass(eq=False, slots=True)
class _Slot:
    context: ContextHandle
    proxy_key: str | None
    created_at: datetime
    uses: int = 0
    retired: bool = False


@dataclass(eq=False, slots=True)
class BrowserSession:
    """One leased context; pages opened here are closed when the session ends."""

    _manager: "BrowserManager"
    _slot: _Slot
    _pages: list[MapsPage] = field(default_factory=list)
    _permanent: bool = False
    """The in-page transport's session: held for the life of the process."""

    @property
    def transient(self) -> bool:
        """Whether this is one search or place read, not the transport's permanent session."""
        return not self._permanent

    async def new_page(self) -> MapsPage:
        """Open a tab in this session's context (``PageClosedError`` when it was aborted)."""
        page = await self._slot.context.new_page()
        self._pages.append(page)
        self._manager.count_page()
        return page

    def retire(self) -> None:
        """Close the context when the session ends instead of returning it to the pool."""
        self._slot.retired = True

    async def close_page(self, page: MapsPage) -> None:
        """Close one page early."""
        if page in self._pages:
            self._pages.remove(page)
        await page.close()

    async def _close_pages(self) -> None:
        pages, self._pages = self._pages, []
        try:
            for page in pages:
                await page.close()
        except BaseException:
            # Interrupted, typically by a cancellation landing on the close: pages may be left
            # open, so the whole context is closed later instead of being returned to the pool.
            self.retire()
            raise


class BrowserManager:
    """Owns Chrome for the ``maps`` module; implements the ``BrowserLifecycle`` port."""

    def __init__(self, tuning: MapsTuning, clock: Clock, launcher: BrowserLauncher) -> None:
        self._tuning = tuning
        self._clock = clock
        self._launcher = launcher
        self._lock = asyncio.Lock()
        self._browser: BrowserHandle | None = None
        self._user_agent: str | None = None
        self._idle: list[_Slot] = []
        self._live: list[_Slot] = []
        self._active = 0
        """Search and place sessions currently leased; the transport's permanent one excluded."""
        self._pages = 0
        self._background: set[asyncio.Future[None]] = set()
        """Context closes that must finish even when their caller was cancelled."""
        self._generation = 0
        """Bumped by every ``close_contexts``: a context created across an abort is closed."""
        self._gates: dict[Purpose, asyncio.Semaphore] = {
            "search": asyncio.Semaphore(tuning.search_concurrency),
            "place": asyncio.Semaphore(tuning.place_page_concurrency),
            "transport": asyncio.Semaphore(1),
        }

    async def user_agent(self) -> str:
        """The user agent of the installed Chrome, read once at launch."""
        await self._ensure_browser()
        return self._user_agent or ""

    @asynccontextmanager
    async def session(
        self, *, proxy: Proxy | None, purpose: Purpose = "search"
    ) -> AsyncIterator[BrowserSession]:
        """Lease a context for one search (or one place read) and release it afterwards.

        ``purpose="transport"`` leases for as long as the caller lives instead (the in-page
        transport's page); every other session ends with its ``async with`` block.
        """
        permanent = purpose == "transport"
        async with self._gates[purpose]:
            slot = await self._lease(proxy, transient=not permanent)
            session = BrowserSession(self, slot, _permanent=permanent)
            try:
                yield session
            finally:
                try:
                    await session._close_pages()  # the session's owner
                finally:
                    # Also when a cancellation lands on the page close just above: a slot never
                    # released would keep the active count above zero, and the browser would
                    # never be recycled.
                    await self._release(session)

    def count_page(self) -> None:
        """Count one opened page towards the recycle limit."""
        self._pages += 1

    async def close_contexts(self) -> int:
        """Close every live context (active ones too); return how many were open."""
        async with self._lock:
            slots, self._live, self._idle = self._live, [], []
            self._generation += 1
        for slot in slots:
            slot.retired = True
            await slot.context.close()
        return len(slots)

    async def abort_active(self) -> int:
        """Alias of ``close_contexts`` used on job cancel (02 §4.7)."""
        return await self.close_contexts()

    async def aclose(self) -> None:
        """Close contexts, the browser and the driver; nothing of Chrome survives."""
        await self.close_contexts()
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)
        async with self._lock:
            browser, self._browser = self._browser, None
        if browser is not None:
            await browser.close()
        await self._launcher.aclose()

    async def _ensure_browser(self) -> BrowserHandle:
        async with self._lock:
            if self._browser is not None:
                return self._browser
            browser = await self._launcher.launch(self._tuning.browser_mode)
            try:
                reported = await _read_user_agent(browser)
            except BaseException:
                await browser.close()
                raise
            if HEADLESS_MARKER in reported or not reported:
                await browser.close()
                msg = "Chrome reports a HeadlessChrome user agent; Maps needs headed Chrome"
                raise ConfigError(msg)
            self._browser, self._user_agent = browser, reported
            return browser

    async def _lease(self, proxy: Proxy | None, *, transient: bool) -> _Slot:
        """Take a fitting idle context or create one; a ``transient`` lease counts as active.

        The lease counts as active before its first await, so a release elsewhere can never
        recycle the browser while this lease is still creating its context; a lease that
        fails or is cancelled takes the count back.
        """
        if transient:
            self._active += 1  # no await before this: nothing can interleave
        try:
            key = None if proxy is None else proxy.label
            slot = await self._reuse_idle(key)
            return slot if slot is not None else await self._new_slot(proxy, key)
        except BaseException:
            if transient:
                self._active -= 1
            raise

    async def _new_slot(self, proxy: Proxy | None, key: str | None) -> _Slot:
        """A fresh context, registered as live with no await in between (cancel-safe)."""
        browser = await self._ensure_browser()
        generation = self._generation
        creating = asyncio.ensure_future(browser.new_context(ContextOptions(proxy=proxy)))
        try:
            context = await asyncio.shield(creating)
        except asyncio.CancelledError:
            # Cancelled while Chrome creates it: close the context once it exists.
            creating.add_done_callback(self._close_orphan)
            raise
        if generation != self._generation:
            # ``close_contexts`` ran while it was being created: it would outlive the abort.
            await self._close_shielded(context)
            raise PageClosedError
        slot = _Slot(context, key, self._clock.now(), uses=1)
        self._live.append(slot)  # synchronous: a cancellation cannot land between the two
        return slot

    async def _reuse_idle(self, key: str | None) -> _Slot | None:
        """The idle context for ``key``, closing expired ones; ``None`` when there is none."""
        stale: list[_Slot] = []
        async with self._lock:
            for slot in list(self._idle):
                if slot.proxy_key != key:
                    continue
                self._idle.remove(slot)
                if not self._expired(slot):
                    slot.uses += 1
                    return slot
                self._live.remove(slot)
                stale.append(slot)
        for slot in stale:
            await slot.context.close()  # outside the lock: a slow close must not block leasing
        return None

    def _expired(self, slot: _Slot) -> bool:
        age = (self._clock.now() - slot.created_at).total_seconds()
        return slot.uses >= self._tuning.context_max_uses or age >= self._tuning.context_max_age_s

    async def _release(self, session: BrowserSession) -> None:
        """Give the session's context back to the pool or close it; recycle the browser if idle."""
        slot = session._slot
        # Bookkeeping first and without any await, so a cancellation cannot leave the slot
        # counted as active or in neither the pool nor the live list.
        if session.transient:
            self._active -= 1
        alive = slot in self._live
        keep = alive and not slot.retired and not self._expired(slot)
        if keep:
            self._idle.append(slot)
        elif alive:
            self._live.remove(slot)
        recycle = self._active == 0 and self._pages >= self._tuning.browser_max_pages
        if alive and not keep:
            await self._close_shielded(slot.context)
        if recycle:
            await self._recycle()

    async def _close_shielded(self, context: ContextHandle) -> None:
        """Close a context even if the caller is cancelled meanwhile (it would leak otherwise)."""
        task = asyncio.ensure_future(context.close())
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        await asyncio.shield(task)

    def _close_orphan(self, creating: "asyncio.Future[ContextHandle]") -> None:
        if creating.cancelled() or creating.exception() is not None:
            return
        task = asyncio.ensure_future(creating.result().close())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _recycle(self) -> None:
        """Close every context and the browser, unless a lease started meanwhile."""
        async with self._lock:
            if self._active > 0:
                return  # a lease began after the release decided: the next release recycles
            slots, self._live, self._idle = self._live, [], []
            browser, self._browser = self._browser, None
            self._pages = 0
        for slot in slots:
            slot.retired = True
            await slot.context.close()
        if browser is not None:
            await browser.close()


async def _read_user_agent(browser: BrowserHandle) -> str:
    context = await browser.new_context(ContextOptions())
    try:
        page = await context.new_page()
        value = await page.evaluate(READ_USER_AGENT)
    finally:
        await context.close()
    return value if isinstance(value, str) else ""
