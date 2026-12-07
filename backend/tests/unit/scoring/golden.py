"""Golden leads A, B, C, D and D' from 03-coverage-scoring.md B4, plus lead builders.

Only the fields named in B4 are set; everything else is ``None`` or empty.
"""

import uuid
from collections.abc import Iterable

from leadatlas.domain import (
    BusinessId,
    Cms,
    Contact,
    ContactFlag,
    ContactKind,
    EnrichMode,
    FetchStatus,
    GeoPoint,
    LeadView,
    PhoneLineType,
    PhoneNumber,
    Pixel,
    Place,
    PlaceIds,
    PlaceSource,
    SocialPlatform,
    TechProfile,
    WebsiteKind,
    WebsiteProfile,
    Weekday,
)
from leadatlas.domain.models.place import Address
from tests.fakes.clock import DEFAULT_START

ALL_FIELDS = frozenset({"phone_raw", "address", "primary_category", "hours", "location"})


def place(
    *,
    rating: float | None = None,
    reviews: int | None = None,
    fields: Iterable[str] = (),
    status: str | None = None,
) -> Place:
    """Return a place with the listed completeness fields present."""
    present = frozenset(fields)
    return Place(
        ids=PlaceIds(place_id="ChIJgolden"),
        name="Golden Clinic",
        rating=rating,
        review_count=reviews,
        status_text=status,
        phone_raw="+8801712345678" if "phone_raw" in present else None,
        address=Address(full="1 Road, Dhaka") if "address" in present else Address(),
        primary_category="Dentist" if "primary_category" in present else None,
        hours={Weekday.MONDAY: ("9 AM-5 PM",)} if "hours" in present else None,
        location=GeoPoint(lat=23.81, lng=90.41) if "location" in present else None,
        source=PlaceSource.FAST_SEARCH,
        fetched_at=DEFAULT_START,
    )


def phone(line_type: PhoneLineType, *, valid: bool = True) -> PhoneNumber:
    """Return a Bangladeshi phone number of ``line_type``."""
    return PhoneNumber(
        e164="+8801712345678",
        national="01712-345678",
        country_code="BD",
        line_type=line_type,
        is_valid=valid,
    )


def email(value: str, *flags: ContactFlag) -> Contact:
    """Return an email contact with ``flags``."""
    return Contact(
        kind=ContactKind.EMAIL,
        value=value,
        sources=("https://golden.example/contact",),
        confidence=0.9,
        is_official=True,
        flags=frozenset(flags),
    )


def social(platform: SocialPlatform) -> Contact:
    """Return a social profile contact."""
    return Contact(
        kind=ContactKind.SOCIAL,
        value=f"https://{platform.value}.example/golden",
        platform=platform,
        sources=("https://golden.example/",),
        confidence=0.9,
        is_official=True,
    )


def phone_contact() -> Contact:
    """Return a phone found on the website."""
    return Contact(
        kind=ContactKind.PHONE,
        value="+8801712345678",
        sources=("https://golden.example/",),
        confidence=0.8,
        is_official=True,
    )


def site(
    *,
    contacts: Iterable[Contact] = (),
    tech: TechProfile | None = None,
    status: FetchStatus = FetchStatus.HTTP,
    mismatch: bool = False,
) -> WebsiteProfile:
    """Return a crawled website profile."""
    return WebsiteProfile(
        domain="golden.example",
        start_url="https://golden.example/",
        fetch_status=status,
        enrich_mode=EnrichMode.KEY_PAGES,
        pages_crawled=3,
        contacts=tuple(contacts),
        tech=tech,
        mismatch=mismatch,
        crawled_at=DEFAULT_START,
    )


def lead(
    listing: Place,
    *,
    kind: WebsiteKind,
    number: PhoneNumber | None = None,
    website: WebsiteProfile | None = None,
) -> LeadView:
    """Return a lead view."""
    return LeadView(
        business_id=BusinessId(uuid.UUID(int=1)),
        place=listing,
        phone=number,
        website_kind=kind,
        website=website,
        first_seen_at=DEFAULT_START,
        last_seen_at=DEFAULT_START,
    )


LEAD_A = lead(
    place(rating=4.6, reviews=180, fields=ALL_FIELDS, status="Open ⋅ Closes 9 PM"),
    kind=WebsiteKind.SITE,
    number=phone(PhoneLineType.MOBILE),
    website=site(
        contacts=(
            email(
                "info@golden.example", ContactFlag.OWN_DOMAIN, ContactFlag.ROLE, ContactFlag.MX_OK
            ),
            email("dr.rahman@golden.example", ContactFlag.OWN_DOMAIN, ContactFlag.MX_OK),
            social(SocialPlatform.FACEBOOK),
            social(SocialPlatform.INSTAGRAM),
        ),
        tech=TechProfile(
            cms=Cms.WORDPRESS,
            pixels=frozenset({Pixel.META, Pixel.GOOGLE_ADS, Pixel.GOOGLE_ANALYTICS}),
            mobile_friendly=True,
            https=True,
        ),
    ),
)
LEAD_B = lead(
    place(rating=4.4, reviews=320, fields=ALL_FIELDS),
    kind=WebsiteKind.NONE,
    number=phone(PhoneLineType.FIXED_LINE),
)
LEAD_C = lead(
    place(rating=3.9, reviews=45, fields=ALL_FIELDS - {"hours"}),
    kind=WebsiteKind.SOCIAL_ONLY,
    number=phone(PhoneLineType.MOBILE),
)
LEAD_D = lead(
    place(rating=4.8, reviews=12, fields=ALL_FIELDS - {"hours"}),
    kind=WebsiteKind.SITE,
    number=phone(PhoneLineType.VOIP),
    website=site(
        contacts=(email("golden@gmail.com", ContactFlag.FREE_MAIL, ContactFlag.MX_FAIL),),
        tech=TechProfile(
            cms=None, pixels=frozenset({Pixel.META}), mobile_friendly=False, https=False
        ),
    ),
)
LEAD_D_CLOSED = LEAD_D.model_copy(
    update={"place": LEAD_D.place.model_copy(update={"status_text": "Permanently closed"})}
)
