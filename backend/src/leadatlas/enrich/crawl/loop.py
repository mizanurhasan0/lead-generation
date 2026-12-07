"""The queue loop of 04-enrich.md section 4.7 step 8, the stop table and the early exit (4.9)."""

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from leadatlas.domain import ContactKind, EnrichMode, FetchResult, FetchStatus
from leadatlas.enrich.crawl.dedup import dedup_key
from leadatlas.enrich.crawl.links import Link, extract_links
from leadatlas.enrich.crawl.pages import Page
from leadatlas.enrich.crawl.probes import looks_not_found
from leadatlas.enrich.crawl.queue import LinkQueue
from leadatlas.enrich.crawl.seeds import NOT_FOUND
from leadatlas.enrich.crawl.state import WALL_CLOCK_RESERVE_S
from leadatlas.enrich.fetch.urls import registrable_domain

if TYPE_CHECKING:
    from leadatlas.enrich.crawl.session import CrawlSession

DEEP_EXIT_BUCKET = 60
DEEP_IDLE_PAGES = 6
OUT_OF_SCOPE = "redirect: out of scope"
WALL_CLOCK = "budget: wall clock"
CONSECUTIVE = "budget: consecutive failures"
RENDER_CAP = "budget: render cap reached"
_KINDS = (ContactKind.EMAIL, ContactKind.PHONE, ContactKind.SOCIAL)


@dataclass(frozen=True, slots=True)
class _Load:
    """What one queue entry produced: an HTTP result, a rendered page, a failure, or nothing."""

    result: FetchResult | None = None
    page: Page | None = None
    failed: bool = False


class CrawlLoop:
    """Pops batches in queue order, fetches them concurrently, processes them in order."""

    def __init__(self, session: "CrawlSession", queue: LinkQueue, mandatory: set[str]) -> None:
        self._s = session
        self._run = session.run
        self._queue = queue
        self._mandatory = mandatory
        self._attempted: set[str] = set()
        self._home_key = dedup_key(session.outcome.final_url or session.ident.start_url)

    async def run(self) -> None:
        """Crawl until a stop condition of the 4.7 table fires."""
        run, limits = self._run, self._run.limits
        parallel = self._s.deps.settings.crawl_site_parallel
        while not run.stopped and self._queue and run.pages_crawled < limits.max_pages:
            if run.attempts >= limits.attempts:
                return
            if run.remaining() < WALL_CLOCK_RESERVE_S:
                run.stop(WALL_CLOCK)
                return
            room = min(parallel, limits.max_pages - run.pages_crawled)
            batch = [link for _ in range(room) if (link := self._queue.pop()) is not None]
            if not batch:
                return
            for link in batch:
                self._attempted.add(link.key)
                run.seen.add(link.key)
            for link, loaded in zip(batch, await self._load(batch), strict=True):
                await self._process(link, loaded)
            if run.consecutive_failures >= self._s.deps.settings.crawl_max_consecutive_failures:
                run.stop(CONSECUTIVE)
            if not run.stopped and self._early_exit():
                return

    async def _load(self, batch: list[Link]) -> list[_Load]:
        loader, run = self._s.loader, self._run
        if not run.site_csr:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(loader.fetch(link.url, run)) for link in batch]
            return [_Load(result=task.result()) for task in tasks]
        loaded: list[_Load] = []
        for link in batch:  # rendering within one site is sequential (04 section 3)
            if loader.render_cap_reached(run):
                run.stop(RENDER_CAP)
                loaded.append(_Load())
            elif loader.can_render(run):
                page = await loader.render_direct(link.url, run)
                loaded.append(_Load(page=page, failed=page is None))
            else:
                loaded.append(_Load(result=await loader.fetch(link.url, run)))
        return loaded

    async def _process(self, link: Link, loaded: _Load) -> None:
        run = self._run
        if run.site_blocked is not None:
            return
        page = await self._page(link, loaded)
        if page is None:
            return
        final_key = dedup_key(page.final_url)
        if link.probe and (final_key == self._home_key or looks_not_found(page.info.title)):
            return
        if final_key in run.seen and final_key != link.key:
            return  # a redirect onto a page that was already crawled
        run.consecutive_failures = 0
        await self._s.extract(page, kind=link.kind, homepage=False)
        if run.mode is EnrichMode.DEEP and link.depth < run.limits.depth:
            for child in extract_links(page.info, page.final_url, run.site_domain, link.depth + 1):
                if await self._s.robots.allowed(child.url):
                    self._queue.push(child)

    async def _page(self, link: Link, loaded: _Load) -> Page | None:
        run, loader = self._run, self._s.loader
        if loaded.page is not None or loaded.failed or loaded.result is None:
            run.consecutive_failures += loaded.failed
            return self._in_scope(loaded.page)
        result = loaded.result
        if link.probe and result.error in NOT_FOUND:
            return None  # a probe answering 404/410 is neither an attempt nor a failure
        final = result.final_url or link.url
        if result.html is not None and registrable_domain(final) != run.site_domain:
            run.record(FetchStatus.ERROR, OUT_OF_SCOPE)
            run.consecutive_failures += 1
            return None
        page = await loader.accept(link.url, result, run, homepage=False)
        if page is None:
            run.consecutive_failures += 1
            return None
        if loader.needs_render(page) and run.site_blocked is None:
            page = await loader.escalate(page, run)
        return self._in_scope(page)

    def _in_scope(self, page: Page | None) -> Page | None:
        """Drop a page whose final URL (after rendering too) left the site: a failed attempt."""
        if page is None or registrable_domain(page.final_url) == self._run.site_domain:
            return page
        self._run.outcomes.append((FetchStatus.ERROR, OUT_OF_SCOPE))
        self._run.consecutive_failures += 1
        return None

    def _early_exit(self) -> bool:
        if all(key in self._attempted for key in self._mandatory):
            threshold = self._s.deps.settings.official_confidence_threshold
            contacts = self._s.rank()
            if all(
                any(c.kind is k and c.confidence >= threshold for c in contacts) for k in _KINDS
            ):
                return True
        return (
            self._run.mode is EnrichMode.DEEP
            and not self._queue.has_bucket_at_least(DEEP_EXIT_BUCKET)
            and self._s.evidence.no_progress >= DEEP_IDLE_PAGES
        )
