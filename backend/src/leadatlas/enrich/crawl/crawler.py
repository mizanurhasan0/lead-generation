"""``DefaultSiteCrawler``: the ``SiteCrawler`` port (04-enrich.md section 4)."""

from leadatlas.domain import (
    Clock,
    ConfigError,
    EnrichMode,
    InvalidInput,
    ListingHints,
    PageRenderer,
    PhoneNormalizer,
    SafeFetcher,
    Settings,
    WebsiteProfile,
)
from leadatlas.enrich.crawl.analysis import PageAnalyzer, TextFetcher
from leadatlas.enrich.crawl.assemble import fallback_domain, unusable_profile
from leadatlas.enrich.crawl.seeds import identity_of
from leadatlas.enrich.crawl.session import CrawlSession, Deps
from leadatlas.enrich.crawl.state import CrawlRun, Limits
from leadatlas.enrich.fetch.urls import MAX_URL_CHARS, UrlRejected, host_of, normalise_url


class DefaultSiteCrawler:
    """Crawls one business website per call and returns its ``WebsiteProfile``.

    Remote failures are recorded in the profile; only programmer errors raise. Extraction,
    ranking and tech detection come from the injected ``analyzer`` (see ``analysis.py``).
    """

    def __init__(  # noqa: PLR0913 - 04 section 4 signature plus the injected seams
        self,
        settings: Settings,
        fetcher: SafeFetcher,
        renderer: PageRenderer | None,
        phones: PhoneNormalizer,
        clock: Clock,
        *,
        analyzer: PageAnalyzer,
        robots_fetcher: TextFetcher | None = None,
    ) -> None:
        if robots_fetcher is None and isinstance(fetcher, TextFetcher):
            robots_fetcher = fetcher
        if settings.crawl_respect_robots and robots_fetcher is None:
            msg = "crawl_respect_robots needs a fetcher with fetch_text (HttpSafeFetcher)"
            raise ConfigError(msg)
        self._deps = Deps(settings, fetcher, renderer, phones, clock, analyzer, robots_fetcher)

    async def crawl(
        self, website_url: str, hints: ListingHints, mode: EnrichMode
    ) -> WebsiteProfile:
        """Crawl the site behind ``website_url`` as deeply as ``mode`` allows."""
        if mode is EnrichMode.OFF:
            msg = "crawl() is never called with EnrichMode.OFF"
            raise InvalidInput(msg)
        deps = self._deps
        clock = deps.clock
        run = CrawlRun(mode, Limits.for_mode(mode, deps.settings), clock, clock.now(), "")
        listed = normalise_url(website_url, deps.settings.fetch_allowed_ports)
        if isinstance(listed, UrlRejected):
            domain = fallback_domain(host_of(website_url), website_url)
            start = website_url.strip()[:MAX_URL_CHARS]
            return unusable_profile(run, domain, start, listed)
        ident = identity_of(listed)
        run.input_domain = ident.input_domain
        return await CrawlSession(deps, run, ident, hints).execute()
