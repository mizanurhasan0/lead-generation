"""The production ``PageAnalyzer`` adapter over T1.4's extractors, ranking and tech rules."""

import asyncio
import threading
from typing import Any, cast

import pytest

from leadatlas.domain import (
    Cms,
    ContactKind,
    ListingHints,
    PageDoc,
    PageKind,
    SocialPlatform,
)
from leadatlas.enrich import SiteContext
from leadatlas.enrich import extract as extract_module
from leadatlas.jobs import ExtractorPageAnalyzer
from tests.unit.enrich.crawl.helpers import Rig, site_pages

HTML = """<html><head><meta name="generator" content="WordPress 6.4">
<meta name="viewport" content="width=device-width"></head>
<body><p>Call us: <a href="tel:+8801712345678">+880 1712 345678</a></p>
<a href="mailto:info@acmedental.com">info@acmedental.com</a>
<a href="https://www.facebook.com/acmedental">Facebook</a>
<footer>wp-content/themes/acme</footer></body></html>"""

HINTS = ListingHints(name="Acme Dental", phone_e164="+8801712345678", country_code="BD")


def analyzer() -> ExtractorPageAnalyzer:
    return ExtractorPageAnalyzer(max_per_kind=10, max_per_platform=3, official_threshold=0.6)


def home(html: str = HTML) -> PageDoc:
    return PageDoc(
        url="https://acmedental.com/", html=html, is_homepage=True, page_kind=PageKind.HOME
    )


async def test_extract_rank_and_tech() -> None:
    adapter = analyzer()
    doc = home()
    findings = await asyncio.to_thread(adapter.extract, doc, regions=("BD",))
    keys = adapter.contact_keys(findings)
    assert {"info@acmedental.com", "+8801712345678"} <= keys
    site = SiteContext("acmedental.com", "acmedental.com", HINTS, ("BD",))
    contacts = adapter.rank([findings], site=site, threshold=0.6)
    kinds = {c.kind for c in contacts}
    assert {ContactKind.EMAIL, ContactKind.PHONE, ContactKind.SOCIAL} <= kinds
    email = next(c for c in contacts if c.kind is ContactKind.EMAIL)
    assert email.value == "info@acmedental.com"
    tech = adapter.detect_tech([doc], homepage_final_url="https://acmedental.com/", headers=())
    assert tech.cms is Cms.WORDPRESS
    assert tech.https is True


def test_detect_tech_skips_unseen_docs() -> None:
    tech = analyzer().detect_tech([home()], homepage_final_url="http://acmedental.com/", headers=())
    assert tech.https is False
    assert tech.cms is None  # the page was never extracted, so it is not parsed here


def recording_parse_page(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Make ``parse_page`` record the thread it runs on; returns that list."""
    threads: list[int] = []
    real = extract_module.parse_page

    def recording(doc: PageDoc) -> object:
        threads.append(threading.get_ident())
        return real(doc)

    monkeypatch.setattr("leadatlas.jobs.page_analyzer.parse_page", recording)
    return threads


async def test_crawler_never_parses_on_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real crawl with the production analyzer.

    ``DefaultSiteCrawler`` hands ``extract`` to a worker thread and ``detect_tech`` reads only
    what ``extract`` parsed, so ``parse_page`` never runs on the event loop. A crawler that
    called ``extract`` directly would put the loop's thread into the list.
    """
    threads = recording_parse_page(monkeypatch)
    rig: Any = Rig(site_pages(), analyzer=cast(Any, analyzer()))
    profile = await rig.crawl()
    assert len(threads) >= 2  # the home page and the contact page were both parsed
    assert threading.get_ident() not in threads
    assert profile.tech is not None and profile.tech.https is True  # read from the parsed pages


async def test_detect_tech_never_parses_on_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """``detect_tech`` itself never parses, even for a page ``extract`` has not seen.

    It runs on the event loop. The ``extract`` call below is on a worker thread only because
    this test put it there; that the crawler does the same is proved by
    ``test_crawler_never_parses_on_the_event_loop``.
    """
    threads = recording_parse_page(monkeypatch)
    adapter = analyzer()
    seen = home()
    await asyncio.to_thread(adapter.extract, seen, regions=())
    unseen = home(HTML.replace("WordPress", "Other"))
    tech = adapter.detect_tech([seen, unseen], homepage_final_url=None, headers=())
    assert tech.cms is Cms.WORDPRESS
    assert len(threads) == 1
    assert threading.get_ident() not in threads


def test_social_contact_for_redirected_homepage() -> None:
    adapter = analyzer()
    contact = adapter.social_contact("https://www.facebook.com/acmedental")
    assert contact is not None
    assert contact.platform is SocialPlatform.FACEBOOK
    assert contact.kind is ContactKind.SOCIAL
    assert adapter.social_contact("https://example.com/not-social") is None


def test_rank_rejects_foreign_findings() -> None:
    adapter = analyzer()
    site = SiteContext("acmedental.com", "acmedental.com", HINTS, ())
    try:
        adapter.rank([object()], site=site, threshold=0.6)
    except TypeError as exc:
        assert "ExtractorPageAnalyzer" in str(exc)
    else:  # pragma: no cover - the assertion above must fire
        raise AssertionError
