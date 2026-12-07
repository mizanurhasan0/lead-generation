"""``detect_tech`` (04-enrich.md section 10)."""

import pytest

from leadatlas.domain import Cms, PageDoc, PageKind, Pixel
from leadatlas.enrich.extract import ParsedPage, parse_page
from leadatlas.enrich.tech import detect_tech

HOME = "https://r.com/"


def parsed(head: str = "", body: str = "", *, home: bool = True) -> ParsedPage:
    html = f"<html><head>{head}</head><body>{body}</body></html>"
    kind = PageKind.HOME if home else PageKind.OTHER
    return parse_page(PageDoc(url=HOME, html=html, is_homepage=home, page_kind=kind))


CMS_CASES = [
    (Cms.WORDPRESS, '<meta name="generator" content="WordPress 6.5">', ""),
    (Cms.WORDPRESS, "", '<link href="/wp-content/themes/x.css">'),
    (Cms.SHOPIFY, "", '<script src="https://cdn.shopify.com/s/x.js"></script>'),
    (Cms.WIX, '<meta name="generator" content="Wix.com Website Builder">', ""),
    (Cms.SQUARESPACE, "", "<script>Static.SQUARESPACE_CONTEXT = {}</script>"),
    (Cms.WEBFLOW, "", '<html data-wf-site="abc"><div class="w-webflow-badge"></div>'),
    (Cms.OTHER, '<meta name="generator" content="Joomla! - Open Source">', ""),
    (Cms.OTHER, "", '<img src="/sites/default/files/a.png"><script>Drupal.settings={}</script>'),
]


@pytest.mark.parametrize(("cms", "head", "body"), CMS_CASES)
def test_tech_cms(cms: Cms, head: str, body: str) -> None:
    assert detect_tech([parsed(head, body)], homepage_final_url=HOME).cms is cms


def test_weak_signals_sum_across_pages_and_single_weak_is_not_enough() -> None:
    weak = parsed(body="<div class='wp-block-group'></div>")
    assert detect_tech([weak], homepage_final_url=HOME).cms is None
    other = parsed(body="<a href='/wp-json/'>x</a>", home=False)
    assert detect_tech([weak, other], homepage_final_url=HOME).cms is Cms.WORDPRESS


def test_highest_score_wins_ties_by_table_order() -> None:
    page = parsed(
        body="<script src='https://cdn.shopify.com/x'></script><link href='/wp-content/x'>"
    )
    assert detect_tech([page], homepage_final_url=HOME).cms is Cms.WORDPRESS
    page = parsed(
        body="<script src='https://cdn.shopify.com/x'>window.Shopify={}</script>"
        "<link href='/wp-content/x'>"
    )
    assert detect_tech([page], homepage_final_url=HOME).cms is Cms.SHOPIFY


def test_header_and_cookie_signals() -> None:
    headers = [
        ("X-Pingback", "https://r.com/xmlrpc.php"),
        ("set-cookie", "wp-settings-1=abc; path=/"),
    ]
    tech = detect_tech([parsed()], homepage_final_url=HOME, headers=headers)
    assert tech.cms is Cms.WORDPRESS
    sq = detect_tech(
        [parsed()],
        homepage_final_url=HOME,
        headers=[("server", "Squarespace"), ("set-cookie", "crumb=x")],
    )
    assert sq.cms is Cms.SQUARESPACE
    pixels = detect_tech(
        [],
        homepage_final_url=None,
        headers=[("set-cookie", "_fbp=1"), ("set-cookie", "_ttp=2"), ("set-cookie", "bad")],
    )
    assert pixels.pixels == {Pixel.META, Pixel.TIKTOK}


ALL_PIXELS = (
    "<script src='https://connect.facebook.net/en_US/fbevents.js'></script>"
    "<script>gtag('config', 'AW-123456789');</script>"
    "<script src='https://www.googletagmanager.com/gtag/js?id=G-ABCDEF1234'></script>"
    "<script src='https://bat.bing.com/bat.js'></script>"
    "<script>_linkedin_partner_id = '1';</script>"
    "<script>ttq.load('X');</script>"
)


def test_tech_cms_and_pixels() -> None:
    tech = detect_tech([parsed(body=ALL_PIXELS)], homepage_final_url=HOME)
    assert tech.pixels == frozenset(Pixel)
    assert tech.cms is None


@pytest.mark.parametrize(
    ("snippet", "pixel"),
    [
        ("fbq('init', '1');", Pixel.META),
        ("<img src='https://www.facebook.com/tr?id=1'>", Pixel.META),
        ("var google_conversion_id = 1;", Pixel.GOOGLE_ADS),
        ("ga('create', 'UA-1234567-1');", Pixel.GOOGLE_ANALYTICS),
        ('id: "UA-12345-12"', Pixel.GOOGLE_ANALYTICS),
        ("window.uetq = [];", Pixel.BING_ADS),
        ("https://px.ads.linkedin.com/collect?pid=1", Pixel.LINKEDIN_INSIGHT),
        ("TiktokAnalyticsObject", Pixel.TIKTOK),
    ],
)
def test_single_pixel_signals(snippet: str, pixel: Pixel) -> None:
    assert detect_tech([parsed(body=snippet)], homepage_final_url=HOME).pixels == {pixel}


def test_tech_gtm_alone_is_no_pixel() -> None:
    gtm = "<script src='https://www.googletagmanager.com/gtm.js?id=GTM-ABC123'></script>"
    sdk = "<script src='https://connect.facebook.net/en_US/sdk.js'></script>"
    ids = "<p>'AW-123' and 'G-ABC' are too short</p>"
    tech = detect_tech([parsed(body=gtm + sdk + ids)], homepage_final_url=HOME)
    assert tech.pixels == frozenset()


def test_mobile_and_https() -> None:
    responsive = parsed('<meta name="viewport" content="width = device-width, initial-scale=1">')
    fixed = parsed('<meta name="viewport" content="width=1024">')
    assert detect_tech([responsive], homepage_final_url=HOME).mobile_friendly is True
    assert detect_tech([fixed], homepage_final_url=HOME).mobile_friendly is False
    assert detect_tech([parsed()], homepage_final_url=HOME).mobile_friendly is False
    not_home = parsed('<meta name="viewport" content="width=device-width">', home=False)
    tech = detect_tech([not_home], homepage_final_url=None)
    assert tech.mobile_friendly is None
    assert tech.https is None
    assert detect_tech([], homepage_final_url="http://r.com/").https is False
    assert detect_tech([], homepage_final_url="HTTPS://r.com/").https is True
