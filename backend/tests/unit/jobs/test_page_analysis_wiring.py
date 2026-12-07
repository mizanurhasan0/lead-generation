"""The production page analysis, as the composition root wires it (R5.4, W1-12, W1-15).

The crawler of a container must be built with ``ExtractorPageAnalyzer``, and the crawler (not
the analyzer) must hand each page to it off the event loop. Both are shown on the real crawler
of a ``cli`` container: its own session method analyses one page while a spy records the thread.
"""

import threading

import pytest

from leadatlas import bootstrap
from leadatlas.domain import EnrichMode, FetchStatus, ListingHints, PageDoc, PageKind
from leadatlas.enrich import PageFindings
from leadatlas.enrich.crawl.crawler import DefaultSiteCrawler
from leadatlas.enrich.crawl.pages import Page
from leadatlas.enrich.crawl.seeds import identity_of
from leadatlas.enrich.crawl.session import CrawlSession
from leadatlas.enrich.crawl.state import CrawlRun, Limits
from leadatlas.enrich.fetch.htmlinfo import scan_html
from leadatlas.enrich.fetch.urls import NormalisedUrl, normalise_url
from leadatlas.jobs import ExtractorPageAnalyzer
from tests.unit.jobs.bootstrap_support import settings

HTML = """<html><body><p>Call us at <a href="mailto:info@acmedental.com">info@acmedental.com</a>
or on <a href="https://www.facebook.com/acmedental">Facebook</a>.</p></body></html>"""
HINTS = ListingHints(name="Acme Dental", country_code="US")
URL = "https://acmedental.com/"


async def test_crawler_gets_the_production_analyzer_and_parses_off_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container = bootstrap.build_container(settings(), "cli")
    try:
        deps = container.deps
        assert deps is not None
        crawler = deps.crawler
        assert isinstance(crawler, DefaultSiteCrawler)
        crawl = crawler._deps  # the crawler's own collaborators: what the session is built from
        analyzer = crawl.analyzer
        assert isinstance(analyzer, ExtractorPageAnalyzer)

        threads: list[int] = []
        original = analyzer.extract

        def spy(doc: PageDoc, *, regions: tuple[str, ...]) -> PageFindings:
            threads.append(threading.get_ident())
            return original(doc, regions=regions)

        monkeypatch.setattr(analyzer, "extract", spy)
        limits = Limits.for_mode(EnrichMode.HOMEPAGE, crawl.settings)
        run = CrawlRun(
            EnrichMode.HOMEPAGE, limits, crawl.clock, crawl.clock.now(), "acmedental.com"
        )
        listed = normalise_url(URL, frozenset(crawl.settings.fetch_allowed_ports))
        assert isinstance(listed, NormalisedUrl)
        session = CrawlSession(crawl, run, identity_of(listed), HINTS)
        page = Page(
            url=URL,
            final_url=URL,
            html=HTML,
            info=scan_html(HTML),
            headers=(),
            status=FetchStatus.HTTP,
            error=None,
        )
        await session.extract(page, kind=PageKind.HOME, homepage=True)
    finally:
        await container.aclose()
    assert len(threads) == 1
    assert threads[0] != threading.get_ident()  # parsed in a worker thread, not on the loop
    (findings,) = session.evidence.findings
    assert "info@acmedental.com" in analyzer.contact_keys(findings)
