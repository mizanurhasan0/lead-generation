"""Website and technology signals of the catalogue (03-coverage-scoring.md B2, rows 8-14).

Tech facts are only known for a crawled, matching site; anything else scores 0 as "not checked".
"""

from collections.abc import Mapping
from types import MappingProxyType

from leadatlas.domain import Cms, FetchStatus, Pixel, TechProfile, WebsiteKind
from leadatlas.scoring.facts import LeadFacts
from leadatlas.scoring.signal_base import FULL, HALF, SignalValue


def _dns_error(f: LeadFacts) -> bool:
    return f.website is not None and f.website.fetch_status is FetchStatus.DNS_ERROR


def has_site(f: LeadFacts) -> SignalValue:
    """Own website, confirmed by a crawl."""
    if f.website_kind is not WebsiteKind.SITE:
        return SignalValue(0, "No own website")
    if f.crawl_ok:
        return SignalValue(FULL, "Website reachable")
    if _dns_error(f):
        return SignalValue(0, "Website domain does not resolve")
    return SignalValue(HALF, "Website listed, not confirmed")


def https(f: LeadFacts) -> SignalValue:
    """HTTPS seen on the crawled site."""
    if f.tech is not None and f.tech.https is True:
        return SignalValue(FULL, "HTTPS enabled")
    return SignalValue(0, "No HTTPS or not checked")


def mobile_friendly(f: LeadFacts) -> SignalValue:
    """Mobile layout seen on the crawled site."""
    if f.tech is not None and f.tech.mobile_friendly is True:
        return SignalValue(FULL, "Mobile friendly")
    return SignalValue(0, "Not mobile friendly or not checked")


CMS_NAMES: Mapping[Cms, str] = MappingProxyType(
    {
        Cms.WORDPRESS: "WordPress",
        Cms.SHOPIFY: "Shopify",
        Cms.WIX: "Wix",
        Cms.SQUARESPACE: "Squarespace",
        Cms.WEBFLOW: "Webflow",
    }
)


def cms(f: LeadFacts) -> SignalValue:
    """Known site builder or CMS."""
    found = f.tech.cms if f.tech is not None else None
    if found is not None and found in CMS_NAMES:
        return SignalValue(FULL, f"Built on {CMS_NAMES[found]}")
    if found is Cms.OTHER:
        return SignalValue(HALF, "Other CMS")
    return SignalValue(0, "CMS not detected")


AD_PIXEL_VALUES = (0, 700, 900, FULL)
"""Value by number of installed ad pixels: 0, 1, 2, 3 or more."""


def ad_pixels(f: LeadFacts) -> SignalValue:
    """Installed ad pixels (installed tags, not proof of live campaigns)."""
    if not f.paid:
        return SignalValue(0, "No ad pixels detected")
    value = AD_PIXEL_VALUES[min(len(f.paid), len(AD_PIXEL_VALUES) - 1)]
    return SignalValue(value, "Ad pixels: " + ", ".join(sorted(p.value for p in f.paid)))


def analytics(f: LeadFacts) -> SignalValue:
    """Google Analytics installed."""
    if Pixel.GOOGLE_ANALYTICS in f.pixels:
        return SignalValue(FULL, "Analytics installed")
    return SignalValue(0, "No analytics detected")


GAP_PART = 250


SITE_QUALITY_REASONS: Mapping[tuple[bool, bool], str] = MappingProxyType(
    {
        (True, True): "Site lacks HTTPS and mobile layout",
        (True, False): "Site lacks HTTPS",
        (False, True): "Site lacks a mobile layout",
        (False, False): "Working website",
    }
)
"""Reason by (no HTTPS, no mobile layout) for a crawled site with known tech."""


def _site_quality_gap(tech: TechProfile) -> SignalValue:
    no_https, no_mobile = tech.https is False, tech.mobile_friendly is False
    value = GAP_PART * no_https + GAP_PART * no_mobile
    return SignalValue(value, SITE_QUALITY_REASONS[(no_https, no_mobile)])


def website_gap(f: LeadFacts) -> SignalValue:
    """How much the business needs a (better) website; first match wins."""
    kind, site = f.website_kind, f.website
    if kind in (WebsiteKind.NONE, WebsiteKind.INVALID):
        return SignalValue(FULL, "No website on the listing")
    if kind in (WebsiteKind.SOCIAL_ONLY, WebsiteKind.DIRECTORY):
        return SignalValue(800, "Only a social or directory page")
    # Only SITE remains.
    if _dns_error(f):
        return SignalValue(900, "Website domain does not resolve")
    if site is not None and site.mismatch:
        return SignalValue(600, "Listed website belongs to someone else")
    if f.crawl_ok and f.tech is not None:
        return _site_quality_gap(f.tech)
    return SignalValue(0, "Website not checked")
