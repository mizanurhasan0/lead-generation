"""Fetching one page and the render escalation of 04-enrich.md sections 2.2, 2.3 and 4.8."""

import asyncio
from dataclasses import dataclass, replace

from leadatlas.domain import FetchResult, FetchStatus, PageRenderer, SafeFetcher, Settings
from leadatlas.enrich.crawl.analysis import GuardedFetcher
from leadatlas.enrich.crawl.state import CrawlRun
from leadatlas.enrich.fetch.botwall import detect_csr
from leadatlas.enrich.fetch.call import HopCheck
from leadatlas.enrich.fetch.htmlinfo import PageInfo, scan_html

HELPFUL_TEXT = 200
HELPFUL_FACTOR = 2
RENDERER_DISABLED = "csr: renderer disabled"
RENDER_NOT_AVAILABLE = "budget: render not available"
RENDER_CAP = "budget: render cap reached"
HTML_STATUSES = frozenset({FetchStatus.HTTP, FetchStatus.TOO_LARGE, FetchStatus.RENDERED})


@dataclass(frozen=True, slots=True)
class Page:
    """A page whose HTML can reach the extractors, with its effective status for 11.2."""

    url: str
    final_url: str
    html: str
    info: PageInfo
    headers: tuple[tuple[str, str], ...]
    status: FetchStatus
    error: str | None


class PageLoader:
    """HTTP fetch, CSR detection and rendering for one crawl; never raises for remote failures."""

    def __init__(
        self,
        settings: Settings,
        fetcher: SafeFetcher,
        renderer: PageRenderer | None,
        hop_check: HopCheck | None = None,
    ) -> None:
        self._settings = settings
        self._fetcher = fetcher
        self._renderer = renderer
        self._hop_check = hop_check

    async def fetch(self, url: str, run: CrawlRun) -> FetchResult:
        """One HTTP attempt under the remaining budget (not yet recorded); redirect hops inside
        the fetcher are robots-checked when the fetcher supports it."""
        timeout = max(min(self._settings.fetch_timeout_s, run.remaining()), 0.0)
        max_bytes = self._settings.fetch_max_bytes
        if self._hop_check is not None and isinstance(self._fetcher, GuardedFetcher):
            return await self._fetcher.fetch_guarded(
                url, timeout_s=timeout, max_bytes=max_bytes, hop_check=self._hop_check
            )
        return await self._fetcher.fetch(url, timeout_s=timeout, max_bytes=max_bytes)

    async def render(self, url: str, run: CrawlRun) -> FetchResult:
        """One render attempt, recorded and counted against ``render_max_per_site``."""
        assert self._renderer is not None  # noqa: S101 - callers check ``can_render`` first
        timeout = max(min(self._settings.render_timeout_s, run.remaining()), 0.0)
        result = await self._renderer.render(url, timeout_s=timeout)
        run.renders += 1
        run.record(result.status, result.error)
        if result.status is FetchStatus.BLOCKED and run.site_blocked is None:
            run.site_blocked = result.error
        return result

    def can_render(self, run: CrawlRun) -> bool:
        """Return whether one more render is allowed (4.8)."""
        return (
            self._renderer is not None
            and not run.render_useless
            and run.renders < self._settings.render_max_per_site
            and run.remaining() >= self._settings.render_min_budget_s
        )

    async def accept(
        self, url: str, result: FetchResult, run: CrawlRun, *, homepage: bool
    ) -> Page | None:
        """Record an HTTP attempt; return the page when it carries HTML (CSR not handled yet)."""
        run.note_block(result, homepage=homepage)
        if result.html is None or result.status not in HTML_STATUSES:
            run.record(result.status, result.error)
            return None
        info = await asyncio.to_thread(scan_html, result.html)
        page = Page(
            url,
            result.final_url or url,
            result.html,
            info,
            result.headers,
            result.status,
            result.error,
        )
        if self.needs_render(page):
            run.attempts += 1  # the outcome is decided by ``escalate``
        else:
            run.record(result.status, result.error)
        return page

    @staticmethod
    def needs_render(page: Page) -> bool:
        """Return whether 2.2 classifies an HTTP page as client-side rendered."""
        return page.status is FetchStatus.HTTP and detect_csr(page.html, page.info) is not None

    async def escalate(self, page: Page, run: CrawlRun) -> Page:
        """Render a CSR page when allowed; otherwise keep the HTTP HTML with a failure status."""
        if self._renderer is None:
            return _unrendered(page, run, RENDERER_DISABLED)
        if not self.can_render(run):
            return _unrendered(page, run, RENDER_NOT_AVAILABLE)
        rendered = await self.render(page.url, run)
        if rendered.html is None or rendered.status not in HTML_STATUSES:
            return replace(page, status=rendered.status, error=rendered.error)
        info = await asyncio.to_thread(scan_html, rendered.html)
        helped = len(info.text) >= HELPFUL_TEXT and len(info.text) > HELPFUL_FACTOR * len(
            page.info.text
        )
        run.site_csr = run.site_csr or helped
        run.render_useless = run.render_useless or not helped
        final = rendered.final_url or page.final_url
        return Page(
            page.url, final, rendered.html, info, page.headers, rendered.status, rendered.error
        )

    def render_cap_reached(self, run: CrawlRun) -> bool:
        """Return whether every render of ``render_max_per_site`` was used."""
        return run.renders >= self._settings.render_max_per_site

    async def render_direct(self, url: str, run: CrawlRun) -> Page | None:
        """Render a page of a ``site_csr`` site without an HTTP fetch (2.3)."""
        rendered = await self.render(url, run)
        if rendered.html is None or rendered.status not in HTML_STATUSES:
            return None
        info = await asyncio.to_thread(scan_html, rendered.html)
        final = rendered.final_url or url
        return Page(
            url, final, rendered.html, info, rendered.headers, rendered.status, rendered.error
        )


def _unrendered(page: Page, run: CrawlRun, error: str) -> Page:
    run.outcomes.append((FetchStatus.BUDGET_EXHAUSTED, error))
    return replace(page, status=FetchStatus.BUDGET_EXHAUSTED, error=error)
