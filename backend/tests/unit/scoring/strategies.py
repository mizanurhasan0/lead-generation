"""Hypothesis strategy for random but valid ``LeadView`` objects."""

from hypothesis import strategies as st

from leadatlas.domain import (
    Cms,
    Contact,
    ContactFlag,
    FetchStatus,
    LeadView,
    PhoneLineType,
    Pixel,
    SocialPlatform,
    TechProfile,
    WebsiteKind,
)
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

STATUS_TEXTS = (None, "Open ⋅ Closes 9 PM", "Temporarily closed", "Permanently closed")

emails = st.builds(
    lambda i, flags: email(f"user{i}@example.com", *flags),
    st.integers(0, 9),
    st.frozensets(st.sampled_from(ContactFlag), max_size=4),
)
contacts: st.SearchStrategy[Contact] = st.one_of(
    emails,
    st.sampled_from(SocialPlatform).map(social),
    st.just(phone_contact()),
)
techs = st.none() | st.builds(
    TechProfile,
    cms=st.none() | st.sampled_from(Cms),
    pixels=st.frozensets(st.sampled_from(Pixel)),
    mobile_friendly=st.none() | st.booleans(),
    https=st.none() | st.booleans(),
)


@st.composite
def leads(draw: st.DrawFn) -> LeadView:
    """Draw a lead with any combination of listing, phone and website facts."""
    listing = place(
        rating=draw(st.none() | st.floats(0, 5)),
        reviews=draw(st.none() | st.integers(0, 5_000)),
        fields=draw(st.frozensets(st.sampled_from(sorted(ALL_FIELDS)))),
        status=draw(st.sampled_from(STATUS_TEXTS)),
    )
    number = draw(st.none() | st.builds(phone, st.sampled_from(PhoneLineType), valid=st.booleans()))
    kind = draw(st.sampled_from(WebsiteKind))
    website = None
    if kind is WebsiteKind.SITE and draw(st.booleans()):
        mismatch = draw(st.booleans())
        website = site(
            contacts=() if mismatch else draw(st.lists(contacts, max_size=6)),
            tech=draw(techs),
            status=draw(st.sampled_from(FetchStatus)),
            mismatch=mismatch,
        )
    return lead(listing, kind=kind, number=number, website=website)
