from leadatlas.domain import (
    CheckOutcome,
    EmailHost,
    EnrichMode,
    FetchStatus,
    ListingHints,
)
from tests.fakes import (
    DEFAULT_START,
    UNSCRIPTED_DOMAIN,
    CrawlCall,
    FakeClock,
    FakeDomainVerifier,
    FakeFetcher,
    FakeRenderer,
    FakeSiteCrawler,
    FetchCall,
    RenderCall,
    dns_error,
)
from tests.fakes.factories import make_fetch_result, make_website_profile

HINTS = ListingHints(name="Acme", phone_e164=None, category=None, country_code=None)


async def test_fetcher_maps_urls_and_unknown_is_dns_error() -> None:
    page = make_fetch_result("https://a.example/")
    fetcher = FakeFetcher({"https://a.example/": page})
    assert await fetcher.fetch("https://a.example/", timeout_s=10, max_bytes=100) == page
    missing = await fetcher.fetch("https://b.example/", timeout_s=5, max_bytes=1)
    assert missing.status is FetchStatus.DNS_ERROR
    assert missing == dns_error("https://b.example/")
    assert fetcher.calls[1] == FetchCall(url="https://b.example/", timeout_s=5, max_bytes=1)


async def test_renderer_maps_urls() -> None:
    page = make_fetch_result("https://a.example/", status=FetchStatus.RENDERED)
    renderer = FakeRenderer({"https://a.example/": page})
    assert await renderer.render("https://a.example/", timeout_s=20) == page
    assert (await renderer.render("https://x/", timeout_s=1)).status is FetchStatus.DNS_ERROR
    assert renderer.calls[0] == RenderCall(url="https://a.example/", timeout_s=20)


async def test_site_crawler_known_and_unreachable() -> None:
    profile = make_website_profile()
    crawler = FakeSiteCrawler(FakeClock(), {"https://acme.example/": profile})
    assert await crawler.crawl("https://acme.example/", HINTS, EnrichMode.KEY_PAGES) == profile
    gone = await crawler.crawl("https://WWW.Gone.example/x", HINTS, EnrichMode.DEEP)
    assert gone.domain == "gone.example"
    assert gone.fetch_status is FetchStatus.DNS_ERROR
    assert gone.contacts == ()
    assert gone.crawled_at == DEFAULT_START
    assert crawler.calls[1] == CrawlCall(
        website_url="https://WWW.Gone.example/x", hints=HINTS, mode=EnrichMode.DEEP
    )
    nohost = await crawler.crawl("not a url", HINTS, EnrichMode.HOMEPAGE)
    assert nohost.domain == ""


async def test_domain_verifier() -> None:
    ok = CheckOutcome(succeeded=True, valid=True, exists=True, reason=None)
    verifier = FakeDomainVerifier({"acme.example": (ok, EmailHost.GOOGLE_WORKSPACE)})
    assert await verifier.check_mail_domain("acme.example") == (ok, EmailHost.GOOGLE_WORKSPACE)
    assert await verifier.check_mail_domain("x.example") == (UNSCRIPTED_DOMAIN, None)
    assert verifier.checked == ["acme.example", "x.example"]
