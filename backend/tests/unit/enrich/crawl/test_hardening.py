# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Crawler regressions from the T1.3 security review: robots failures, scope after rendering."""

import httpx
import pytest

from leadatlas.domain import EnrichMode, FetchResult, FetchStatus, Settings
from leadatlas.enrich.crawl.crawler import DefaultSiteCrawler
from leadatlas.enrich.crawl.robots_gate import RobotsGate
from tests.unit.enrich.crawl.helpers import (
    H1,
    HINTS,
    HOME,
    SITE,
    FakePhones,
    Rig,
    SiteFetcher,
    StubAnalyzer,
    failed,
    page,
)
from tests.unit.enrich.fetch.helpers import FakeResolver, Harness, fixture_text, html_response


@pytest.mark.parametrize(
    ("robots", "status", "error"),
    [
        (failed("r", FetchStatus.DNS_ERROR, "dns: no such host"), FetchStatus.DNS_ERROR, "dns: no such host"),
        (failed("r", FetchStatus.UNSAFE_TARGET, "unsafe: non-public address"), FetchStatus.UNSAFE_TARGET, "unsafe: non-public address"),
        (failed("r", FetchStatus.DNS_ERROR, "dns: timeout"), FetchStatus.DNS_ERROR, "dns: timeout"),
    ],
)  # fmt: skip
async def test_robots_transport_failure_is_the_seed_attempt(
    robots: FetchResult, status: FetchStatus, error: str
) -> None:
    every = {f"{scheme}://{host}/robots.txt": robots for scheme in ("https", "http")
             for host in ("www.brightsidebakery.com", "brightsidebakery.com")}  # fmt: skip
    rig = Rig({}, robots=every)
    profile = await rig.crawl()
    assert (profile.fetch_status, profile.error) == (status, error)
    assert rig.fetcher.calls == []  # the page itself was never requested
    if status is FetchStatus.UNSAFE_TARGET:
        assert len(rig.fetcher.text_calls) == 1  # unsafe stops probing at once


async def test_robots_real_fetcher_nxdomain_and_private() -> None:
    for resolver, status in [
        (FakeResolver({}), FetchStatus.DNS_ERROR),
        (FakeResolver({}, default=("10.0.0.5",)), FetchStatus.UNSAFE_TARGET),
        (FakeResolver({}, timeouts={"www.brightsidebakery.com", "brightsidebakery.com"}), FetchStatus.DNS_ERROR),
    ]:  # fmt: skip
        harness = Harness(lambda _r: html_response(HOME), resolver=resolver)
        crawler = DefaultSiteCrawler(Settings(), harness.fetcher, None, FakePhones(), harness.clock,
                                     analyzer=StubAnalyzer())  # fmt: skip
        profile = await crawler.crawl(H1, HINTS, EnrichMode.HOMEPAGE)
        assert profile.fetch_status is status
        assert profile.error != "robots: disallowed"


async def test_robots_redirect_problems_mean_unavailable() -> None:
    for error in ("redirect: too many", "redirect: https downgrade"):
        fetcher = SiteFetcher(
            {}, robots={f"{SITE}/robots.txt": failed("r", FetchStatus.ERROR, error, 301)}
        )
        gate = RobotsGate(Settings(), fetcher, lambda: 30.0)
        assert await gate.allowed(f"{SITE}/contact")


async def test_redirect_hops_are_robots_checked() -> None:
    robots = {
        "https://www.brightsidebakery.com/robots.txt": "User-agent: *\nAllow: /",
        "https://shop.brightsidebakery.com/robots.txt": "User-agent: *\nDisallow: /",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        host, path = request.headers["host"], request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, headers={"content-type": "text/plain"},
                                  text=robots[f"https://{host}/robots.txt"])  # fmt: skip
        if host == "www.brightsidebakery.com" and path == "/":
            return html_response(HOME.replace('href="/contact"', 'href="/go-contact"'))
        if path == "/go-contact":
            return httpx.Response(
                302, headers={"location": "https://shop.brightsidebakery.com/contact"}
            )
        return html_response("<p>shop</p>")

    harness = Harness(handler)
    crawler = DefaultSiteCrawler(Settings(crawl_blind_probes=0), harness.fetcher, None, FakePhones(),
                                 harness.clock, analyzer=StubAnalyzer(confidence=0.3))  # fmt: skip
    await crawler.crawl(H1, HINTS, EnrichMode.KEY_PAGES)
    requested = [(r.headers["host"], r.url.path) for r in harness.requests]
    assert ("www.brightsidebakery.com", "/go-contact") in requested
    assert ("shop.brightsidebakery.com", "/robots.txt") in requested
    assert ("shop.brightsidebakery.com", "/contact") not in requested  # refused before sending


async def test_rendered_page_out_of_scope_is_dropped() -> None:
    shell = fixture_text("csr_shell/home.html")
    rendered = fixture_text("csr_shell/home.rendered.html")
    pages = {H1: page(H1, shell.replace("</body>", '<a href="/contact">Contact</a></body>'))}
    renders = {
        H1: page(H1, rendered, status=FetchStatus.RENDERED),
        f"{SITE}/contact": page(f"{SITE}/contact", '<a href="mailto:x@other-site.com">m</a>' + rendered,
                                final_url="https://www.other-site.com/contact", status=FetchStatus.RENDERED),
    }  # fmt: skip
    rig = Rig(pages, renders=renders, analyzer=StubAnalyzer(confidence=0.3))
    profile = await rig.crawl()
    assert profile.pages_crawled == 1
    assert all("other-site" not in c.value for c in profile.contacts)
    assert [d.url for d in rig.analyzer.extracted] == [H1]

    escalated = {H1: page(H1, HOME), f"{SITE}/contact": page(f"{SITE}/contact", shell)}
    renders = {f"{SITE}/contact": page(f"{SITE}/contact", rendered, final_url="https://www.other-site.com/",
                                       status=FetchStatus.RENDERED)}  # fmt: skip
    rig = Rig(escalated, renders=renders, analyzer=StubAnalyzer(confidence=0.3))
    await rig.crawl()
    assert rig.renderer is not None
    assert rig.renderer.calls[0].url == f"{SITE}/contact"
    assert "https://www.other-site.com/" not in [d.url for d in rig.analyzer.extracted]


async def test_deep_jsonld_does_not_crash_the_crawl() -> None:
    body = HOME.replace(
        "</body>", '<script type="application/ld+json">' + "[" * 199_000 + "</script></body>"
    )
    harness = Harness(lambda _r: html_response(body))
    crawler = DefaultSiteCrawler(Settings(crawl_respect_robots=False), harness.fetcher, None, FakePhones(),
                                 harness.clock, analyzer=StubAnalyzer())  # fmt: skip
    profile = await crawler.crawl(H1, HINTS, EnrichMode.KEY_PAGES)
    assert profile.fetch_status is FetchStatus.HTTP
