"""Builders shared by the repository contract tests."""

from datetime import datetime, timedelta
from typing import Any

from leadatlas.domain import (
    BusinessId,
    Contact,
    ContactFlag,
    ContactKind,
    FetchStatus,
    LeadFilter,
    LeadView,
    PageRequest,
    PhoneLineType,
    PhoneNumber,
    Place,
    SocialPlatform,
    UpsertResult,
    WebsiteKind,
    WebsiteProfile,
)
from tests.contract.repos.conftest import Harness
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_place, make_website_profile

DHAKA = {"lat": 23.7808, "lng": 90.4106}


def place(
    place_id: str | None = None,
    *,
    cid: str | None = None,
    data_id: str | None = None,
    at: datetime = DEFAULT_START,
    **fields: Any,
) -> Place:
    """A place with the given ids, fetched at ``at``."""
    ids = {"place_id": place_id, "cid": cid, "data_id": data_id}
    return make_place(place_id, **{"ids": ids, "fetched_at": at, **fields})


def located(place_id: str | None = None, **fields: Any) -> Place:
    """A place with an address and a location, so it has a fingerprint."""
    base: dict[str, Any] = {
        "address": {"full": "12 Road 7, Dhanmondi, Dhaka"},
        "location": DHAKA,
    }
    return place(place_id, **{**base, **fields})


def phone(e164: str = "+8801712345678") -> PhoneNumber:
    """A valid Bangladeshi mobile number."""
    return PhoneNumber(
        e164=e164,
        national="01712-345678",
        country_code="BD",
        line_type=PhoneLineType.MOBILE,
        is_valid=True,
    )


async def upsert(
    h: Harness,
    p: Place,
    kind: WebsiteKind = WebsiteKind.NONE,
    domain: str | None = None,
    ph: PhoneNumber | None = None,
) -> UpsertResult:
    """Upsert through the harness."""
    return await h.repos.businesses.upsert(p, ph, kind, website_domain=domain)


async def all_leads(h: Harness, flt: LeadFilter | None = None) -> list[LeadView]:
    """Every lead matching ``flt`` (default: all), via ``stream``."""
    return [lead async for lead in h.repos.businesses.stream(flt or LeadFilter())]


async def ids_of(h: Harness, flt: LeadFilter) -> list[BusinessId]:
    """Business ids of one big page."""
    page = await h.repos.businesses.search(flt, PageRequest(limit=200))
    return [lead.business_id for lead in page.items]


def email(value: str, *flags: ContactFlag, official: bool = False) -> Contact:
    """An email contact."""
    return Contact(
        kind=ContactKind.EMAIL,
        value=value,
        sources=("https://acme.example/contact",),
        confidence=0.9,
        is_official=official,
        flags=frozenset(flags),
    )


def social(url: str) -> Contact:
    """A Facebook contact."""
    return Contact(
        kind=ContactKind.SOCIAL,
        value=url,
        platform=SocialPlatform.FACEBOOK,
        sources=("https://acme.example/",),
        confidence=0.7,
        is_official=True,
    )


def crawl(
    *contacts: Contact,
    at: datetime = DEFAULT_START,
    pages: int = 3,
    status: FetchStatus = FetchStatus.HTTP,
    domain: str = "acme.example",
    **fields: object,
) -> WebsiteProfile:
    """A crawl result of ``domain``."""
    return make_website_profile(
        domain,
        contacts=contacts,
        crawled_at=at,
        pages_crawled=pages,
        fetch_status=status,
        **fields,
    )


def later(seconds: float, base: datetime = DEFAULT_START) -> datetime:
    """``base`` plus ``seconds``."""
    return base + timedelta(seconds=seconds)
