"""Dedup key, link scoring, whole-token matching and skip rules (04 sections 4.4-4.6)."""

import pytest

from leadatlas.domain import EnrichMode, PageKind, Settings
from leadatlas.enrich.crawl.dedup import dedup_key, strip_tracking
from leadatlas.enrich.crawl.links import (
    Link,
    classify_link,
    extract_links,
    skip_reason,
    url_skip_reason,
)
from leadatlas.enrich.crawl.lists import cctld_region, is_social_host, phone_regions
from leadatlas.enrich.crawl.probes import blind_probes, looks_not_found, probe_paths
from leadatlas.enrich.crawl.queue import LinkQueue
from leadatlas.enrich.crawl.state import Limits
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.unit.enrich.fetch.helpers import fixture_text

SITE = "https://www.polyglotdental.com/"


def test_dedup_key() -> None:
    same = [
        "https://www.Example.com/About/",
        "http://example.com/About",
        "https://example.com:443/About/index.html",
        "https://example.com/About/?utm_source=x&gclid=1#team",
        "https://example.com/%41bout",
    ]
    assert {dedup_key(u) for u in same} == {"example.com/About?"}
    assert dedup_key("https://example.com/?b=2&a=1&ref=x") == "example.com?a=1&b=2"
    assert dedup_key("https://example.com:8080/x/default.aspx") == "example.com:8080/x?"
    assert dedup_key("https://example.com:bad/") == "example.com?"
    assert strip_tracking("a=1&utm_medium=web&fbclid=2&b=") == "a=1&b="


def _links() -> dict[str, Link]:
    info = scan_html(fixture_text("links_multilang/home.html"))
    return {
        link.url.removeprefix(SITE[:-1]): link
        for link in extract_links(info, SITE, "polyglotdental.com", 1)
    }


def test_link_scoring() -> None:
    links = _links()
    contact = links["/contact-us/"]
    assert (contact.bucket, contact.kind) == (100, PageKind.CONTACT)
    assert contact.score == 100 + 20  # also linked from the footer: best sighting wins
    assert links["/about-us"].score == 80 + 10
    assert links["/impressum"].score == 90
    assert links["/privacy-policy"].score == 40 + 20
    assert links["/blog/whitening-tips"].score == 10
    deep = extract_links(scan_html('<a href="/kontakt">x</a>'), SITE, "polyglotdental.com", 2)
    assert deep[0].score == 90


@pytest.mark.parametrize(
    ("path", "bucket"),
    [
        ("/de/kontakt", 100), ("/fr/contactez-nous", 100), ("/es/contacto.html", 100),
        ("/it/contatti", 100), ("/pt/fale-conosco", 100), ("/bn/jogajog", 100),
        ("/bn/%E0%A6%AF%E0%A7%8B%E0%A6%97%E0%A6%BE%E0%A6%AF%E0%A7%8B%E0%A6%97", 100),
        ("/bn/page-7", 80),  # native Bengali label
        ("/de/ueber-uns", 80), ("/fr/qui-sommes-nous", 80), ("/es/quienes-somos", 80),
        ("/it/chi-siamo", 80), ("/pt/quem-somos", 80), ("/de/standorte", 65), ("/locations", 65),
        ("/help/faq", 60), ("/careers", 50), ("/impressum", 90), ("/mentions-legales", 90),
    ],
)  # fmt: skip
def test_every_language(path: str, bucket: int) -> None:
    assert _links()[path].bucket == bucket


def test_whole_token_matching() -> None:
    assert _links()["/payments/contactless-payment"].bucket == 10
    assert classify_link("https://x.com/contact-us-today")[0] == 100
    assert classify_link("https://x.com/a-b-c-d-contact")[0] == 10  # more than 4 tokens
    assert classify_link("https://x.com/one/two/three/contact")[0] == 100
    assert classify_link("https://x.com/contact/one/two/three")[0] == 10  # only last 3 segments
    assert classify_link("https://x.com/p/1", "Contact us!")[0] == 100
    assert (
        classify_link("https://x.com/p/1", "please click here to read about our long story")[0]
        == 10
    )
    assert classify_link("https://x.com/p/1", "")[0] == 10


def test_skip_rules() -> None:
    links = _links()
    skipped = [
        "/brochure",
        "/files/price-list.pdf",
        "/img/team.jpg",
        "/login",
        "/shop/cart",
        "/wp-admin/",
        "/tag/implants",
        "/news/page/2",
        "/2024/05/new-chair",
        "/?s=braces",
        "/offers?a=1&b=2&c=3&d=4",
        "/a/b/c/d/e/f/g",
    ]
    for path in skipped:
        assert path not in links, path
    assert not any("othersite" in u or u.startswith(("mailto", "tel")) for u in links)
    assert skip_reason("javascript:void(0)") == "scheme"
    assert skip_reason("#top") == "fragment"
    assert skip_reason("") == "fragment"
    assert skip_reason("/a:b") is None
    assert url_skip_reason("https://x.com/" + "a" * 200) == "trap"
    assert url_skip_reason("https://x.com/2024/13/x") is None


def test_base_href_and_scope() -> None:
    html = '<base href="https://www.polyglotdental.com/en/"><a href="team">Team</a>'
    (link,) = extract_links(scan_html(html), SITE, "polyglotdental.com", 1)
    assert link.url == "https://www.polyglotdental.com/en/team"
    foreign = '<base href="https://evil.com/"><a href="team">Team</a>'
    (link,) = extract_links(scan_html(foreign), SITE, "polyglotdental.com", 1)
    assert link.url == "https://www.polyglotdental.com/team"


def test_queue_order_and_bucket_caps() -> None:
    settings = Settings()
    links = [Link(f"https://x.com/c{i}", f"k{i}", 100, PageKind.CONTACT, 100, 1) for i in range(3)]
    low = Link("https://x.com/low", "low", 10, PageKind.OTHER, 10, 1)
    queue = LinkQueue(EnrichMode.KEY_PAGES, Limits.for_mode(EnrichMode.KEY_PAGES, settings), set())
    assert [queue.push(link) for link in [*links, low, links[0]]] == [
        True,
        True,
        True,
        False,
        False,
    ]
    assert queue.best_of(100) == links[0]
    assert queue.best_of(90) is None
    assert queue.has_bucket_at_least(100)
    assert [queue.pop(), queue.pop(), queue.pop()] == [links[0], links[1], None]
    deep = LinkQueue(EnrichMode.DEEP, Limits.for_mode(EnrichMode.DEEP, settings), {"seen"})
    assert not deep.push(Link("https://x.com/s", "seen", 10, PageKind.OTHER, 10, 1))
    for i in range(6):
        deep.push(Link(f"https://x.com/o{i}", f"o{i}", 10, PageKind.OTHER, 10, 1))
    assert len([deep.pop() for _ in range(6)]) == 6
    assert len(deep) == 0


def test_regions_and_probes() -> None:
    assert cctld_region("rahimmotors.com.bd") == "BD"
    assert cctld_region("shop.co.uk") == "GB"
    assert cctld_region("startup.io") is None
    assert cctld_region("site.com") is None
    assert cctld_region("site.eu") is None
    assert cctld_region("") is None
    assert phone_regions("BD", "https://x.com.bd/") == ("BD",)
    assert phone_regions(None, "https://x.de/") == ("DE",)
    assert phone_regions("US", "https://x.de/") == ("US", "DE")
    assert is_social_host("https://m.facebook.com/x")
    assert not is_social_host("https://facebook-fans.example.org/")
    assert probe_paths("AT") == ("/kontakt", "/impressum")
    assert probe_paths("BR") == ("/contato", "/contact")
    assert probe_paths(None) == ("/contact", "/about")
    probes = blind_probes("https://x.fr", "FR", 2)
    assert [(p.url, p.bucket, p.kind, p.probe) for p in probes] == [
        ("https://x.fr/contact", 100, PageKind.CONTACT, True),
        ("https://x.fr/mentions-legales", 90, PageKind.LEGAL, True),
    ]
    assert looks_not_found("Página não encontrada")
    assert looks_not_found("Error 404")
    assert not looks_not_found(None)
