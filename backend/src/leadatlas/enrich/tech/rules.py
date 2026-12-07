"""Our own CMS and pixel rule table (04-enrich.md section 10). Plain substring checks.

It reports tags installed in the page source, not live campaigns: tags injected by a tag
manager are invisible here, and a ``googletagmanager.com/gtm.js`` container alone proves nothing.
"""

import re
from dataclasses import dataclass

from leadatlas.domain import Cms, Pixel

STRONG = 2
WEAK = 1


@dataclass(frozen=True, slots=True)
class CmsRule:
    """Signals for one CMS; strong signals score 2, weak ones 1."""

    cms: Cms
    generator_prefixes: tuple[str, ...] = ()
    """Strong: a ``<meta name="generator">`` starting with one of these (case-insensitive)."""
    generator_names: tuple[str, ...] = ()
    """Strong: a generator naming one of these anywhere (case-insensitive)."""
    strong_html: tuple[str, ...] = ()
    weak_html: tuple[str, ...] = ()
    weak_meta: tuple[str, ...] = ()
    """Weak: a ``<meta>`` with this name exists."""
    cookies: tuple[str, ...] = ()
    cookie_prefixes: tuple[str, ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    """Weak: ``(header name, value substring)``; an empty substring means presence."""


CMS_RULES: tuple[CmsRule, ...] = (
    CmsRule(
        Cms.WORDPRESS,
        generator_prefixes=("wordpress",),
        strong_html=("/wp-content/", "/wp-includes/"),
        weak_html=('rel="https://api.w.org/"', "/wp-json/", "_wpemojiSettings", "wp-block-"),
        cookie_prefixes=("wordpress_", "wp-settings-"),
        headers=(("x-pingback", ""),),
    ),
    CmsRule(
        Cms.SHOPIFY,
        strong_html=("cdn.shopify.com", "Shopify.theme", "window.Shopify"),
        weak_html=("myshopify.com",),
        weak_meta=("shopify-checkout-api-token", "shopify-digital-wallet"),
        cookies=("_shopify_y", "_shopify_s"),
        headers=(("x-shopify-stage", ""), ("x-shopid", "")),
    ),
    CmsRule(
        Cms.WIX,
        generator_prefixes=("wix.com website builder",),
        strong_html=("static.wixstatic.com", "static.parastorage.com"),
        weak_html=("wixBiSession", "wix-thunderbolt", 'id="SITE_CONTAINER"'),
        headers=(("x-wix-request-id", ""),),
    ),
    CmsRule(
        Cms.SQUARESPACE,
        generator_prefixes=("squarespace",),
        strong_html=("Static.SQUARESPACE_CONTEXT", "static1.squarespace.com"),
        weak_html=(
            "squarespace-cdn.com",
            "assets.squarespace.com",
            "<!-- This is Squarespace. -->",
        ),
        cookies=("crumb",),
        headers=(("server", "squarespace"),),
    ),
    CmsRule(
        Cms.WEBFLOW,
        generator_prefixes=("webflow",),
        strong_html=("data-wf-site", "data-wf-page"),
        weak_html=("website-files.com", "uploads-ssl.webflow.com", "w-webflow-badge"),
    ),
    CmsRule(
        Cms.OTHER,
        generator_names=(
            "joomla", "drupal", "typo3", "prestashop", "magento", "ghost", "weebly", "jimdo",
            "duda", "godaddy", "hugo", "blogger",
        ),
        weak_html=(
            "Drupal.settings", "/sites/default/files/", "/components/com_", "typo3temp",
            "cdn2.editmysite.com", "assets.jimstatic.com", "img1.wsimg.com",
            "irp.cdn-website.com",
        ),
        headers=(("x-generator", ""), ("x-drupal-cache", "")),
    ),
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class PixelRule:
    """Signals for one advertising or analytics tag; one signal is enough."""

    pixel: Pixel
    html: tuple[str, ...] = ()
    patterns: tuple[re.Pattern[str], ...] = ()
    cookies: tuple[str, ...] = ()


PIXEL_RULES: tuple[PixelRule, ...] = (
    PixelRule(
        Pixel.META,
        html=("fbevents.js", "fbq('init'", 'fbq("init"', "facebook.com/tr?id="),
        cookies=("_fbp",),
    ),
    PixelRule(
        Pixel.GOOGLE_ADS,
        html=(
            "gtag/js?id=AW-", "googleadservices.com/pagead/conversion", "google_conversion_id",
            "googleads.g.doubleclick.net/pagead/viewthroughconversion",
        ),
        patterns=(re.compile(r"['\"]AW-[0-9]{8,12}(?![0-9])"),),
    ),
    PixelRule(
        Pixel.GOOGLE_ANALYTICS,
        html=(
            "google-analytics.com/analytics.js", "google-analytics.com/ga.js", "gtag/js?id=G-",
            "gtag/js?id=UA-", "ga('create'",
        ),
        patterns=(
            re.compile(r"['\"]G-[A-Z0-9]{8,12}(?![A-Z0-9])"),
            re.compile(r"(?<![A-Za-z0-9])UA-[0-9]{4,10}-[0-9]{1,4}(?![0-9])"),
        ),
        cookies=("_ga", "_gid"),
    ),
    PixelRule(
        Pixel.BING_ADS,
        html=("bat.bing.com/bat.js", "bat.bing.com/action/0?ti=", "window.uetq"),
        cookies=("_uetsid", "_uetvid"),
    ),
    PixelRule(
        Pixel.LINKEDIN_INSIGHT,
        html=(
            "snap.licdn.com/li.lms-analytics/insight.min.js", "_linkedin_partner_id",
            "_linkedin_data_partner_ids", "px.ads.linkedin.com/collect",
        ),
    ),
    PixelRule(
        Pixel.TIKTOK,
        html=("analytics.tiktok.com/i18n/pixel/", "ttq.load(", "TiktokAnalyticsObject"),
        cookies=("_ttp",),
    ),
)  # fmt: skip
