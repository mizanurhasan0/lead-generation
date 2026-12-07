# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""``DefaultSiteCrawler`` end to end over scripted fetches (04-enrich.md sections 4, 11)."""

import pytest

from leadatlas.domain import (
    ContactKind,
    EnrichMode,
    FetchStatus,
    InvalidInput,
    PageKind,
    Settings,
)
from tests.unit.enrich.crawl.helpers import (
    CONTACT,
    H1,
    H2,
    H3,
    H4,
    HOME,
    SITE,
    Rig,
    StubAnalyzer,
    failed,
    not_found,
    page,
    site_pages,
)
from tests.unit.enrich.fetch.helpers import fixture_text


async def test_key_pages_crawl_profile_fields() -> None:
    rig = Rig(site_pages())
    profile = await rig.crawl()
    assert profile.domain == "brightsidebakery.com"
    assert profile.start_url == H1
    assert profile.final_url == H1
    assert profile.fetch_status is FetchStatus.HTTP
    assert profile.enrich_mode is EnrichMode.KEY_PAGES
    assert profile.title == "Brightside Bakery | Fresh bread in Austin"
    assert profile.description is not None
    assert profile.description.startswith("Family bakery")
    assert profile.error is None
    assert not profile.mismatch
    assert profile.tech is not None
    assert profile.tech.https is True
    assert profile.crawled_at == rig.clock.now()
    # queue order: score desc, then first-seen; robots fetched once for the origin
    assert rig.fetcher.calls[:3] == [H1, f"{SITE}/contact", f"{SITE}/impressum"]
    assert rig.fetcher.text_calls == [f"{SITE}/robots.txt"]
    kinds = [d.page_kind for d in rig.analyzer.extracted]
    assert kinds[:3] == [PageKind.HOME, PageKind.CONTACT, PageKind.LEGAL]
    emails = {c.value for c in profile.contacts if c.kind is ContactKind.EMAIL}
    assert emails == {"hello@brightsidebakery.com", "orders@brightsidebakery.com"}


async def test_early_exit_waits_for_mandatory_set() -> None:
    rig = Rig(site_pages())
    profile = await rig.crawl()
    # home already has email, phone and social; the contact (100) and impressum (90) pages
    # must still be attempted before the crawl may stop early
    assert profile.pages_crawled == 3
    assert f"{SITE}/about-us" not in rig.fetcher.calls


async def test_early_exit_requires_all_three_kinds() -> None:
    home = HOME.replace('<a href="https://www.instagram.com/brightsidebakery/">Instagram</a>', "")
    home = home.replace('<a href="https://www.facebook.com/brightsidebakeryatx">Facebook</a>', "")
    contact = CONTACT.replace(
        '<a href="https://www.instagram.com/brightsidebakery/">Instagram</a>', ""
    )
    contact = contact.replace('<a href="https://wa.me/15125550199">message us</a>', "")
    rig = Rig(
        site_pages(**{H1: page(H1, home), f"{SITE}/contact": page(f"{SITE}/contact", contact)})
    )
    profile = await rig.crawl()
    assert profile.pages_crawled == 5  # no social anywhere: full key-page budget used
    weak = Rig(site_pages(), analyzer=StubAnalyzer(confidence=0.3))
    assert (await weak.crawl()).pages_crawled == 5


async def test_crawl_limits_per_mode() -> None:
    home_only = Rig(site_pages())
    profile = await home_only.crawl(mode=EnrichMode.HOMEPAGE)
    assert profile.pages_crawled == 1
    assert home_only.fetcher.calls == [H1]
    assert profile.enrich_mode is EnrichMode.HOMEPAGE

    links = "".join(f'<a href="/p{i}">page {i}</a>' for i in range(30))
    deep_home = f"<html><body><p>{'text ' * 60}</p>{links}</body></html>"
    pages = {H1: page(H1, deep_home)} | {
        f"{SITE}/p{i}": page(
            f"{SITE}/p{i}", f"<html><body><a href='mailto:p{i}@b.com'>m</a></body></html>"
        )
        for i in range(30)
    }
    deep = Rig(pages, analyzer=StubAnalyzer(confidence=0.3))
    profile = await deep.crawl(mode=EnrichMode.DEEP)
    assert profile.pages_crawled == 20
    key = Rig(pages, analyzer=StubAnalyzer(confidence=0.3))
    profile = await key.crawl(mode=EnrichMode.KEY_PAGES)
    assert profile.pages_crawled == 1  # bucket-10 links score below 60 and blind probes 404
    assert key.fetcher.calls[1:] == [f"{SITE}/contact", f"{SITE}/about"]


async def test_off_mode_and_unusable_url() -> None:
    rig = Rig({})
    with pytest.raises(InvalidInput):
        await rig.crawl(mode=EnrichMode.OFF)
    profile = await rig.crawl("ftp://WWW.Example-Shop.com/x")
    assert (profile.fetch_status, profile.error) == (FetchStatus.UNSAFE_TARGET, "unsafe: scheme")
    assert profile.domain == "example-shop.com"
    assert profile.pages_crawled == 0
    assert rig.fetcher.calls == []
    blank = await rig.crawl("   ")
    assert (blank.fetch_status, blank.error, blank.domain) == (
        FetchStatus.ERROR,
        "url: invalid",
        "",
    )


async def test_seed_probing_order_and_stops() -> None:
    rig = Rig({})
    profile = await rig.crawl()
    # DNS failure skips the other variant with the same host
    assert rig.fetcher.calls == [H1, H2]
    assert (profile.fetch_status, profile.error) == (FetchStatus.DNS_ERROR, "dns: no such host")
    assert profile.final_url is None
    assert profile.contacts == ()
    assert profile.tech is None

    ssl = Rig({H1: failed(H1, FetchStatus.SSL_ERROR, "ssl: certificate verify failed"),
               H2: failed(H2, FetchStatus.ERROR, "connect: refused"),
               H3: page(H3, HOME)})  # fmt: skip
    profile = await ssl.crawl(mode=EnrichMode.HOMEPAGE)
    assert ssl.fetcher.calls == [H1, H2, H3]
    assert profile.final_url == H3
    assert profile.tech is not None
    assert profile.tech.https is False
    assert profile.start_url == H1

    blocked = Rig({H1: failed(H1, FetchStatus.BLOCKED, "blocked: cloudflare challenge")})
    profile = await blocked.crawl()
    assert blocked.fetcher.calls == [H1]
    assert (profile.fetch_status, profile.error) == (
        FetchStatus.BLOCKED,
        "blocked: cloudflare challenge",
    )

    for status, error in [(FetchStatus.UNSAFE_TARGET, "unsafe: non-public address"),
                          (FetchStatus.ERROR, "breaker: open, retry in 30s")]:  # fmt: skip
        stopped = Rig({H1: failed(H1, status, error)})
        await stopped.crawl()
        assert stopped.fetcher.calls == [H1]

    timeouts = Rig({u: failed(u, FetchStatus.TIMEOUT, "timeout: total") for u in (H1, H2, H3, H4)})
    profile = await timeouts.crawl()
    assert timeouts.fetcher.calls == [H1, H2]
    assert profile.fetch_status is FetchStatus.TIMEOUT


async def test_listed_path_fallback() -> None:
    listed = f"{SITE}/shops/dhanmondi?utm_source=maps&branch=2"
    pages = {u: not_found(u) for u in (H1, H2, H3, H4)}
    pages[f"{SITE}/shops/dhanmondi?branch=2"] = page(f"{SITE}/shops/dhanmondi?branch=2", HOME)
    rig = Rig(pages)
    profile = await rig.crawl(listed, mode=EnrichMode.HOMEPAGE)
    assert rig.fetcher.calls[-1] == f"{SITE}/shops/dhanmondi?branch=2"
    assert profile.fetch_status is FetchStatus.HTTP
    root = Rig({u: not_found(u) for u in (H1, H2, H3, H4)})
    profile = await root.crawl(mode=EnrichMode.HOMEPAGE)
    assert (profile.fetch_status, profile.error) == (FetchStatus.ERROR, "http: 404")
    assert len(root.fetcher.calls) == 4


async def test_soft_redirects() -> None:
    meta = fixture_text("soft_redirect/meta_refresh.html")
    target = f"{SITE}/en/home.html"
    rig = Rig({H1: page(H1, meta), target: page(target, HOME)})
    profile = await rig.crawl(mode=EnrichMode.HOMEPAGE)
    assert profile.final_url == target
    assert profile.title == "Brightside Bakery | Fresh bread in Austin"

    frames = fixture_text("soft_redirect/frameset.html")
    framed = "https://gulshantailors.weebly-example-host.com/"
    rig = Rig({H1: page(H1, frames), framed: page(framed, HOME)})
    profile = await rig.crawl(mode=EnrichMode.HOMEPAGE)
    assert profile.final_url == framed
    assert profile.domain == "brightsidebakery.com"


async def test_social_redirect_profile() -> None:
    fb = "https://www.facebook.com/brightsidebakeryatx"
    rig = Rig({H1: page(H1, HOME, final_url=fb)})
    profile = await rig.crawl()
    assert profile.pages_crawled == 0
    assert profile.error == "redirect: social profile"
    assert [c.value for c in profile.contacts] == [fb]
    assert rig.analyzer.extracted == []


async def test_rebrand_redirect_moves_site_domain() -> None:
    new = "https://www.brightside-baking.co/"
    home = HOME.replace('href="/contact"', 'href="https://www.brightside-baking.co/contact"')
    rig = Rig({H1: page(H1, home, final_url=new),
               "https://www.brightside-baking.co/contact": page("https://www.brightside-baking.co/contact", CONTACT)})  # fmt: skip
    profile = await rig.crawl()
    assert profile.domain == "brightsidebakery.com"
    assert "https://www.brightside-baking.co/contact" in rig.fetcher.calls
    assert f"{SITE}/impressum" not in rig.fetcher.calls  # old-domain links are out of scope


async def test_consecutive_failures_stop() -> None:
    home = (
        f"<html><body><p>{'text ' * 60}</p>"
        + "".join(f'<a href="/contact-{i}">Contact {i}</a>' for i in range(8))
        + "</body></html>"
    )
    rig = Rig({H1: page(H1, home)}, settings=Settings(crawl_site_parallel=1))
    profile = await rig.crawl(mode=EnrichMode.DEEP)
    assert profile.error == "budget: consecutive failures"
    assert len(rig.fetcher.calls) == 1 + 3
    assert profile.fetch_status is FetchStatus.HTTP  # a later failure never hides real data


async def test_wall_clock_budget() -> None:
    rig = Rig(site_pages(), cost_s=30, analyzer=StubAnalyzer(confidence=0.3))
    profile = await rig.crawl()
    assert profile.error == "budget: wall clock"
    assert profile.pages_crawled >= 1
    starved = Rig(site_pages(), cost_s=61)
    profile = await starved.crawl()
    assert starved.fetcher.calls == [H1]
