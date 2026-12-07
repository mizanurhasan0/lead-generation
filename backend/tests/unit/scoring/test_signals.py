"""Every branch of every signal in 03-coverage-scoring.md B2, and the two curves."""

import pytest

from leadatlas.domain import (
    Cms,
    ContactFlag,
    FetchStatus,
    LeadView,
    PhoneLineType,
    Pixel,
    SocialPlatform,
    TechProfile,
    WebsiteKind,
)
from leadatlas.scoring import SIGNAL_NAMES, WeightedScorer
from leadatlas.scoring.facts import LeadFacts
from leadatlas.scoring.signals import SIGNALS_BY_NAME, rating_permille, reviews_permille
from tests.unit.scoring.golden import (
    ALL_FIELDS,
    email,
    lead,
    phone,
    phone_contact,
    place,
    site,
    social,
)

F = ContactFlag
P = place()


def value(signal: str, subject: LeadView) -> tuple[int, str]:
    v = SIGNALS_BY_NAME[signal].compute(LeadFacts.of(subject))
    return (v.permille, v.reason)


def on_site(*contacts: object, tech: TechProfile | None = None, **kw: object) -> LeadView:
    return lead(P, kind=WebsiteKind.SITE, website=site(contacts=contacts, tech=tech, **kw))  # type: ignore[arg-type]  # test helper forwards typed values


def tech(**kw: object) -> TechProfile:
    return TechProfile.model_validate(kw)


NONE_LEAD = lead(P, kind=WebsiteKind.NONE)
CASES: list[tuple[str, LeadView, int, str]] = [
    (
        "email_deliverable",
        on_site(email("a@x.com", F.MX_OK)),
        1000,
        "Email with a working mail domain",
    ),
    ("email_deliverable", on_site(email("a@x.com")), 500, "Email found, mail domain not verified"),
    ("email_deliverable", on_site(email("a@x.com", F.MX_OK, F.DISPOSABLE)), 0, "No usable email"),
    ("email_deliverable", NONE_LEAD, 0, "No usable email"),
    (
        "email_own_domain",
        on_site(email("a@x.com", F.OWN_DOMAIN)),
        1000,
        "Email on the business's own domain",
    ),
    (
        "email_own_domain",
        on_site(email("a@x.com", F.OWN_DOMAIN, F.MX_FAIL)),
        0,
        "No own-domain email",
    ),
    ("email_personal", on_site(email("a@x.com", F.ROLE), email("b@x.com")), 1000, "Named mailbox"),
    ("email_personal", on_site(email("info@x.com", F.ROLE)), 500, "Role mailbox only"),
    ("email_personal", NONE_LEAD, 0, "No usable email"),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.MOBILE)),
        1000,
        "Mobile number",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.FIXED_OR_MOBILE)),
        800,
        "Fixed-or-mobile number",
    ),
    ("phone", lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.VOIP)), 600, "VoIP number"),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.FIXED_LINE)),
        500,
        "Landline or service number",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.TOLL_FREE)),
        500,
        "Landline or service number",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.UAN)),
        500,
        "Landline or service number",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.PREMIUM_RATE)),
        300,
        "Phone with unknown line type",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.UNKNOWN)),
        300,
        "Phone with unknown line type",
    ),
    (
        "phone",
        lead(P, kind=WebsiteKind.NONE, number=phone(PhoneLineType.MOBILE, valid=False)),
        0,
        "No phone",
    ),
    ("phone", on_site(phone_contact()), 300, "Phone with unknown line type"),
    ("phone", NONE_LEAD, 0, "No phone"),
    (
        "social",
        on_site(
            social(SocialPlatform.X), social(SocialPlatform.GITHUB), social(SocialPlatform.YOUTUBE)
        ),
        1000,
        "3 social profiles",
    ),
    ("social", on_site(social(SocialPlatform.X)), 700, "1 social profile"),
    ("social", lead(P, kind=WebsiteKind.SOCIAL_ONLY), 700, "1 social profile"),
    ("social", NONE_LEAD, 0, "No social profile"),
    ("rating", lead(place(rating=4.0), kind=WebsiteKind.NONE), 667, "Rating 4.0"),
    ("rating", lead(place(rating=0.0), kind=WebsiteKind.NONE), 0, "Rating 0.0"),
    ("rating", NONE_LEAD, 0, "No rating"),
    ("reviews", lead(place(reviews=0), kind=WebsiteKind.NONE), 0, "0 reviews"),
    ("reviews", lead(place(reviews=100), kind=WebsiteKind.NONE), 742, "100 reviews"),
    ("reviews", NONE_LEAD, 0, "No review count"),
    ("has_site", on_site(), 1000, "Website reachable"),
    ("has_site", on_site(status=FetchStatus.RENDERED), 1000, "Website reachable"),
    ("has_site", on_site(status=FetchStatus.DNS_ERROR), 0, "Website domain does not resolve"),
    ("has_site", on_site(status=FetchStatus.TIMEOUT), 500, "Website listed, not confirmed"),
    ("has_site", on_site(mismatch=True), 500, "Website listed, not confirmed"),
    ("has_site", lead(P, kind=WebsiteKind.SITE), 500, "Website listed, not confirmed"),
    ("has_site", lead(P, kind=WebsiteKind.DIRECTORY), 0, "No own website"),
    ("https", on_site(tech=tech(https=True)), 1000, "HTTPS enabled"),
    ("https", on_site(tech=tech(https=False)), 0, "No HTTPS or not checked"),
    (
        "https",
        on_site(tech=tech(https=True), status=FetchStatus.BLOCKED),
        0,
        "No HTTPS or not checked",
    ),
    ("mobile_friendly", on_site(tech=tech(mobile_friendly=True)), 1000, "Mobile friendly"),
    (
        "mobile_friendly",
        on_site(tech=tech(mobile_friendly=None)),
        0,
        "Not mobile friendly or not checked",
    ),
    ("cms", on_site(tech=tech(cms=Cms.SHOPIFY)), 1000, "Built on Shopify"),
    ("cms", on_site(tech=tech(cms=Cms.WIX)), 1000, "Built on Wix"),
    ("cms", on_site(tech=tech(cms=Cms.SQUARESPACE)), 1000, "Built on Squarespace"),
    ("cms", on_site(tech=tech(cms=Cms.WEBFLOW)), 1000, "Built on Webflow"),
    ("cms", on_site(tech=tech(cms=Cms.OTHER)), 500, "Other CMS"),
    ("cms", on_site(tech=tech()), 0, "CMS not detected"),
    ("ad_pixels", on_site(tech=tech(pixels={Pixel.TIKTOK})), 700, "Ad pixels: tiktok"),
    (
        "ad_pixels",
        on_site(tech=tech(pixels={Pixel.BING_ADS, Pixel.LINKEDIN_INSIGHT, Pixel.META})),
        1000,
        "Ad pixels: bing_ads, linkedin_insight, meta",
    ),
    ("ad_pixels", on_site(tech=tech(pixels={Pixel.GOOGLE_ANALYTICS})), 0, "No ad pixels detected"),
    ("analytics", on_site(tech=tech(pixels={Pixel.GOOGLE_ANALYTICS})), 1000, "Analytics installed"),
    ("analytics", on_site(tech=tech()), 0, "No analytics detected"),
    ("website_gap", NONE_LEAD, 1000, "No website on the listing"),
    ("website_gap", lead(P, kind=WebsiteKind.INVALID), 1000, "No website on the listing"),
    ("website_gap", on_site(status=FetchStatus.DNS_ERROR), 900, "Website domain does not resolve"),
    ("website_gap", lead(P, kind=WebsiteKind.SOCIAL_ONLY), 800, "Only a social or directory page"),
    ("website_gap", lead(P, kind=WebsiteKind.DIRECTORY), 800, "Only a social or directory page"),
    ("website_gap", on_site(mismatch=True), 600, "Listed website belongs to someone else"),
    ("website_gap", on_site(tech=tech(https=False, mobile_friendly=True)), 250, "Site lacks HTTPS"),
    (
        "website_gap",
        on_site(tech=tech(https=True, mobile_friendly=False)),
        250,
        "Site lacks a mobile layout",
    ),
    ("website_gap", on_site(tech=tech(https=True, mobile_friendly=True)), 0, "Working website"),
    ("website_gap", on_site(tech=tech()), 0, "Working website"),
    ("website_gap", on_site(), 0, "Website not checked"),
    ("website_gap", lead(P, kind=WebsiteKind.SITE), 0, "Website not checked"),
    (
        "completeness",
        lead(place(fields=ALL_FIELDS), kind=WebsiteKind.NONE),
        1000,
        "5 of 5 listing fields present",
    ),
    ("completeness", NONE_LEAD, 0, "0 of 5 listing fields present"),
    (
        "website_mismatch",
        on_site(mismatch=True),
        1000,
        "Listed website does not match the business",
    ),
    ("website_mismatch", on_site(), 0, ""),
    (
        "email_undeliverable",
        on_site(email("a@x.com", F.MX_FAIL), email("b@x.com", F.DISPOSABLE)),
        1000,
        "All emails fail the mail-domain check",
    ),
    ("email_undeliverable", on_site(email("a@x.com", F.MX_FAIL), email("b@x.com")), 0, ""),
    ("email_undeliverable", NONE_LEAD, 0, ""),
    (
        "closed",
        lead(place(status="PERMANENTLY CLOSED"), kind=WebsiteKind.NONE),
        1000,
        "Permanently closed",
    ),
    (
        "closed",
        lead(place(status="Temporarily closed"), kind=WebsiteKind.NONE),
        300,
        "Temporarily closed",
    ),
    ("closed", lead(place(status="Open now"), kind=WebsiteKind.NONE), 0, ""),
    ("closed", NONE_LEAD, 0, ""),
]


@pytest.mark.parametrize(("signal", "subject", "permille", "reason"), CASES)
def test_signal_tables(signal: str, subject: LeadView, permille: int, reason: str) -> None:
    assert value(signal, subject) == (permille, reason)


def test_every_signal_has_cases() -> None:
    assert {c[0] for c in CASES} == set(SIGNAL_NAMES)


def test_empty_hours_are_not_present() -> None:
    listing = place(fields=ALL_FIELDS).model_copy(update={"hours": {}})
    assert value("completeness", lead(listing, kind=WebsiteKind.NONE))[0] == 800


@pytest.mark.parametrize(
    ("count", "permille"),
    [
        (0, 0),
        (1, 111),
        (10, 386),
        (12, 413),
        (45, 616),
        (100, 742),
        (180, 836),
        (320, 928),
        (500, 1000),
        (100_000, 1000),
    ],
)
def test_curves_reviews(count: int, permille: int) -> None:
    assert reviews_permille(count) == permille


@pytest.mark.parametrize(
    ("rating", "permille"),
    [(3.0, 0), (2.0, 0), (3.5, 333), (3.9, 600), (4.0, 667), (4.4, 933), (4.5, 1000), (5.0, 1000)],
)
def test_curves_rating(rating: float, permille: int) -> None:
    assert rating_permille(rating) == permille


def test_curves_are_non_decreasing() -> None:
    reviews = [reviews_permille(n) for n in range(1_000)]
    ratings = [rating_permille(r / 10) for r in range(51)]
    assert reviews == sorted(reviews)
    assert ratings == sorted(ratings)


def test_unknown_is_not_negative() -> None:
    never_crawled = lead(place(), kind=WebsiteKind.SITE)
    scorer = WeightedScorer()
    for profile in scorer.profile_names():
        result = scorer.score(never_crawled, profile)
        assert all(p.points >= 0 for p in result.parts), profile
    reasons = {p.name: p.reason for p in scorer.score(never_crawled, "default").parts}
    assert reasons["has_site"] == "Website listed, not confirmed"
    assert reasons["https"] == "No HTTPS or not checked"
    assert reasons["email_deliverable"] == "No usable email"
    gap = {p.name: p.reason for p in scorer.score(never_crawled, "needs_website").parts}
    assert gap["website_gap"] == "Website not checked"
