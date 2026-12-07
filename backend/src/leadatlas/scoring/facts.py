"""Facts derived once per lead for the signal catalogue (03-coverage-scoring.md B2).

No scoring logic here. Facts use sets and ``any``/``all`` so contact order never matters.
"""

from dataclasses import dataclass

from leadatlas.domain import (
    Contact,
    ContactFlag,
    ContactKind,
    FetchStatus,
    LeadView,
    PhoneNumber,
    Pixel,
    Place,
    TechProfile,
    WebsiteKind,
    WebsiteProfile,
)

CRAWLED_STATUSES = frozenset({FetchStatus.HTTP, FetchStatus.RENDERED})
UNUSABLE_EMAIL_FLAGS = frozenset({ContactFlag.MX_FAIL, ContactFlag.DISPOSABLE})
PAID_PIXELS = frozenset(
    {Pixel.META, Pixel.GOOGLE_ADS, Pixel.BING_ADS, Pixel.LINKEDIN_INSIGHT, Pixel.TIKTOK}
)


@dataclass(frozen=True, slots=True)
class LeadFacts:
    """What the signals look at, derived from one ``LeadView``.

    ``crawl_ok`` means the listed website was fetched (HTTP or rendered) and is not a
    mismatch. ``tech`` is only set when ``crawl_ok``. ``listing_phone`` is the listing's phone
    when it is valid.
    """

    place: Place
    website_kind: WebsiteKind
    website: WebsiteProfile | None
    crawl_ok: bool
    emails: tuple[Contact, ...]
    usable: tuple[Contact, ...]
    social_count: int
    has_phone_contact: bool
    tech: TechProfile | None
    pixels: frozenset[Pixel]
    paid: frozenset[Pixel]
    listing_phone: PhoneNumber | None

    @classmethod
    def of(cls, lead: LeadView) -> "LeadFacts":
        """Derive the facts of ``lead``; ``lead.score``, ``distance_m`` and ``in_area`` are
        ignored so a score never depends on the job."""
        site = lead.website
        contacts = site.contacts if site is not None else ()
        crawl_ok = site is not None and site.fetch_status in CRAWLED_STATUSES and not site.mismatch
        emails = tuple(c for c in contacts if c.kind is ContactKind.EMAIL)
        usable = tuple(c for c in emails if not c.flags & UNUSABLE_EMAIL_FLAGS)
        platforms = {c.platform for c in contacts if c.kind is ContactKind.SOCIAL}
        social_count = len(platforms)
        if social_count == 0 and lead.website_kind is WebsiteKind.SOCIAL_ONLY:
            social_count = 1  # the listing itself points at a social page
        tech = site.tech if crawl_ok and site is not None else None
        pixels = tech.pixels if tech is not None else frozenset()
        phone = lead.phone if lead.phone is not None and lead.phone.is_valid else None
        return cls(
            place=lead.place,
            website_kind=lead.website_kind,
            website=site,
            crawl_ok=crawl_ok,
            emails=emails,
            usable=usable,
            social_count=social_count,
            has_phone_contact=any(c.kind is ContactKind.PHONE for c in contacts),
            tech=tech,
            pixels=pixels,
            paid=pixels & PAID_PIXELS,
            listing_phone=phone,
        )
