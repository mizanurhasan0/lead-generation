# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Sticky state, rendering, determinism, guard, probes and robots in the crawler (04 4.7-4.10)."""

import asyncio

import pytest

from leadatlas.domain import (
    ConfigError,
    EnrichMode,
    FetchStatus,
    ListingHints,
    Settings,
)
from leadatlas.enrich.crawl.crawler import DefaultSiteCrawler
from leadatlas.enrich.crawl.mismatch import MISMATCH_ERROR
from tests.fakes import FakeClock, FakeFetcher
from tests.unit.enrich.crawl.helpers import (
    CONTACT,
    H1,
    HINTS,
    SITE,
    FakePhones,
    Rig,
    StubAnalyzer,
    failed,
    page,
    site_pages,
)
from tests.unit.enrich.fetch.helpers import fixture_text


async def test_sticky_blocked_and_csr() -> None:
    blocked = site_pages(
        **{
            f"{SITE}/contact": failed(
                f"{SITE}/contact", FetchStatus.BLOCKED, "blocked: http 429", 429
            )
        }
    )
    rig = Rig(blocked, analyzer=StubAnalyzer(confidence=0.3))
    profile = await rig.crawl()
    assert profile.error == "blocked: http 429"
    assert profile.fetch_status is FetchStatus.HTTP
    assert profile.contacts  # contacts already found are kept
    assert f"{SITE}/about-us" not in rig.fetcher.calls

    one_403 = site_pages(
        **{
            f"{SITE}/contact": failed(
                f"{SITE}/contact", FetchStatus.BLOCKED, "blocked: http 403", 403
            )
        }
    )
    rig = Rig(one_403, analyzer=StubAnalyzer(confidence=0.3))
    profile = await rig.crawl()
    assert profile.error is None  # a single 403 on a sub-page is not sticky

    shell = fixture_text("csr_shell/home.html")
    rendered = fixture_text("csr_shell/home.rendered.html")
    csr_site = {H1: page(H1, shell.replace("</body>", '<a href="/contact">Contact</a></body>'))}
    renders = {H1: page(H1, rendered, status=FetchStatus.RENDERED),
               f"{SITE}/contact": page(f"{SITE}/contact", rendered, status=FetchStatus.RENDERED)}  # fmt: skip
    rig = Rig(csr_site, renders=renders, analyzer=StubAnalyzer(confidence=0.3))
    profile = await rig.crawl()
    assert profile.fetch_status is FetchStatus.RENDERED
    assert rig.renderer is not None
    assert [c.url for c in rig.renderer.calls] == [H1, f"{SITE}/contact"]
    assert f"{SITE}/contact" not in rig.fetcher.calls  # site_csr: straight to the renderer


async def test_render_cap_and_budget() -> None:
    shell = fixture_text("csr_shell/home.html")
    links = "".join(f'<a href="/contact-{i}">Contact</a>' for i in range(4))
    pages = {H1: page(H1, shell.replace("</body>", links + "</body>"))}
    rendered = fixture_text("csr_shell/home.rendered.html")
    renders = {u: page(u, rendered, status=FetchStatus.RENDERED)
               for u in [H1] + [f"{SITE}/contact-{i}" for i in range(4)]}  # fmt: skip
    rig = Rig(pages, renders=renders, analyzer=StubAnalyzer(confidence=0.3),
              settings=Settings(render_max_per_site=2))  # fmt: skip
    profile = await rig.crawl(mode=EnrichMode.DEEP)
    assert profile.error == "budget: render cap reached"
    assert rig.renderer is not None
    assert len(rig.renderer.calls) == 2

    disabled = Rig({H1: page(H1, shell)}, no_renderer=True)
    profile = await disabled.crawl(mode=EnrichMode.HOMEPAGE)
    assert (profile.fetch_status, profile.error) == (
        FetchStatus.BUDGET_EXHAUSTED,
        "csr: renderer disabled",
    )
    assert profile.title == "Orbit Coworking"

    failing = Rig({H1: page(H1, shell)}, renders={})
    profile = await failing.crawl(mode=EnrichMode.HOMEPAGE)
    assert profile.fetch_status is FetchStatus.DNS_ERROR  # the render's failure replaces HTTP
    assert profile.error == "dns: no such host"
    assert profile.pages_crawled == 1

    useless = Rig({H1: page(H1, shell)}, renders={H1: page(H1, shell, status=FetchStatus.RENDERED)})
    profile = await useless.crawl(mode=EnrichMode.HOMEPAGE)
    assert profile.fetch_status is FetchStatus.RENDERED


async def test_crawl_is_deterministic_under_concurrency() -> None:
    first = Rig(
        site_pages(), delays={f"{SITE}/contact": 0.02}, analyzer=StubAnalyzer(confidence=0.3)
    )
    second = Rig(
        site_pages(), delays={f"{SITE}/impressum": 0.02}, analyzer=StubAnalyzer(confidence=0.3)
    )
    one, two = await asyncio.gather(first.crawl(), second.crawl())
    assert one.model_dump_json() == two.model_dump_json()
    assert [d.url for d in first.analyzer.extracted] == [d.url for d in second.analyzer.extracted]


async def test_mismatch_profile() -> None:
    parked = fixture_text("mismatch_parked/home.html")
    hints = ListingHints(
        name="Lakeside Family Dentistry", phone_e164="+15125550100", category="Dentist"
    )
    rig = Rig(
        {"https://sunrise-dental-austin.com/": page("https://sunrise-dental-austin.com/", parked)}
    )
    profile = await rig.crawl("sunrise-dental-austin.com", hints=hints)
    assert profile.mismatch
    assert profile.error == MISMATCH_ERROR
    assert (profile.contacts, profile.tech, profile.pages_crawled) == ((), None, 1)
    assert profile.title == "sunrise-dental-austin.com is for sale"
    assert profile.fetch_status is FetchStatus.HTTP
    assert len(rig.fetcher.calls) == 1


async def test_blind_probes() -> None:
    bare = f"<html><body><p>{'Fresh bread daily. ' * 20}</p><a href='/menu'>Menu</a></body></html>"
    probe_ok = page(f"{SITE}/kontakt", CONTACT)
    rig = Rig({H1: page(H1, bare), f"{SITE}/kontakt": probe_ok,
               f"{SITE}/impressum": page(f"{SITE}/impressum", "<title>Seite nicht gefunden</title>")},
              analyzer=StubAnalyzer(confidence=0.3))  # fmt: skip
    hints = HINTS.model_copy(update={"country_code": "DE"})
    profile = await rig.crawl(hints=hints)
    assert rig.fetcher.calls[1:] == [f"{SITE}/kontakt", f"{SITE}/impressum"]
    assert profile.pages_crawled == 2  # the "nicht gefunden" probe is discarded
    assert profile.error is None
    off = Rig({H1: page(H1, bare)}, settings=Settings(crawl_blind_probes=0))
    await off.crawl()
    assert off.fetcher.calls == [H1]


async def test_robots_disallowed_homepage_and_links() -> None:
    robots = {f"{SITE}/robots.txt": page(f"{SITE}/robots.txt", "User-agent: *\nDisallow: /"),
              "https://brightsidebakery.com/robots.txt": page("x", "User-agent: LeadAtlas\nDisallow: /"),
              "http://www.brightsidebakery.com/robots.txt": failed("x", FetchStatus.ERROR, "http: 500", 500),
              "http://brightsidebakery.com/robots.txt": page("x", "User-agent: *\nDisallow: /")}  # fmt: skip
    rig = Rig(site_pages(), robots=robots)
    profile = await rig.crawl()
    assert rig.fetcher.calls == []
    assert (profile.fetch_status, profile.error, profile.pages_crawled) == (
        FetchStatus.ERROR, "robots: disallowed", 0,
    )  # fmt: skip

    partial = {
        f"{SITE}/robots.txt": page("x", "User-agent: *\nDisallow: /contact\nDisallow: /impressum")
    }
    rig = Rig(site_pages(), robots=partial, analyzer=StubAnalyzer(confidence=0.3))
    await rig.crawl()
    assert f"{SITE}/contact" not in rig.fetcher.calls
    assert f"{SITE}/impressum" not in rig.fetcher.calls
    assert f"{SITE}/about-us" in rig.fetcher.calls

    off = Rig(site_pages(), settings=Settings(crawl_respect_robots=False))
    await off.crawl()
    assert off.fetcher.text_calls == []


async def test_robots_needs_text_fetcher() -> None:
    with pytest.raises(ConfigError):
        DefaultSiteCrawler(
            Settings(), FakeFetcher(), None, FakePhones(), FakeClock(), analyzer=StubAnalyzer()
        )
    crawler = DefaultSiteCrawler(
        Settings(crawl_respect_robots=False), FakeFetcher(), None, FakePhones(), FakeClock(),
        analyzer=StubAnalyzer(),
    )  # fmt: skip
    profile = await crawler.crawl(
        "shop.example-cafe.com", ListingHints(name="Cafe"), EnrichMode.HOMEPAGE
    )
    assert profile.fetch_status is FetchStatus.DNS_ERROR
