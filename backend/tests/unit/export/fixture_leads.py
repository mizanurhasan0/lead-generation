"""Six fixed leads covering every column type, scripts, injection and unknown values (E1-E3)."""

import uuid
from datetime import UTC, datetime
from typing import Any

from leadatlas.domain import LeadView

T0 = datetime(2026, 11, 27, 10, 15, 30, 123456, tzinfo=UTC)
T1 = datetime(2026, 11, 28, 8, 0, 0, tzinfo=UTC)


def _contact(
    kind: str, value: str, conf: float, *, official: bool = False, **kw: Any
) -> dict[str, Any]:
    return {
        "kind": kind,
        "value": value,
        "platform": kw.get("platform"),
        "sources": kw.get("sources", ("https://acme.example/contact",)),
        "confidence": conf,
        "is_official": official,
        "flags": kw.get("flags", ()),
    }


def _site(domain: str, **overrides: Any) -> dict[str, Any]:
    site: dict[str, Any] = {
        "domain": domain,
        "start_url": f"https://{domain}/",
        "final_url": f"https://www.{domain}/",
        "fetch_status": "http",
        "enrich_mode": "key_pages",
        "pages_crawled": 4,
        "title": None,
        "description": None,
        "contacts": (),
        "tech": None,
        "email_host": None,
        "crawled_at": T1,
    }
    return {**site, **overrides}


def _place(name: str, **overrides: Any) -> dict[str, Any]:
    place: dict[str, Any] = {
        "ids": {"place_id": None, "cid": None, "data_id": None},
        "name": name,
        "source": "fast_search",
        "fetched_at": T0,
    }
    return {**place, **overrides}


def _lead(n: int, place: dict[str, Any], **overrides: Any) -> LeadView:
    lead: dict[str, Any] = {
        "business_id": str(uuid.UUID(int=n)),
        "place": place,
        "website_kind": "none",
        "first_seen_at": T0,
        "last_seen_at": T1,
    }
    return LeadView.model_validate({**lead, **overrides})


def _full_bangla() -> LeadView:
    contacts = (
        _contact("email", "info@dhakadental.com.bd", 0.92, official=True,
                 flags=("own_domain", "mx_ok", "role", "on_contact_page")),
        _contact("email", "dr.rahman@gmail.com", 0.55, flags=("free_mail", "mx_fail")),
        _contact("phone", "+8801712345678", 0.8, official=True),
        _contact("social", "https://www.facebook.com/dhakadental", 0.9, official=True,
                 platform="facebook"),
        _contact("social", "https://www.instagram.com/dhakadental", 0.7, platform="instagram"),
        _contact("social", "https://wa.me/8801712345678", 0.66, platform="whatsapp"),
        _contact("social", "https://www.youtube.com/@dhakadental", 0.61, platform="youtube"),
    )  # fmt: skip
    place = _place(
        "ঢাকা ডেন্টাল কেয়ার",
        ids={"place_id": "ChIJ0T2NLikpdTERKxE8d61aX_E", "cid": "17361742478123456789",
             "data_id": "0x3755b8b087026b81:0xf0a1b2c3d4e5f607"},
        primary_category="Dental clinic",
        categories=("Dental clinic", "Dentist; Orthodontist", "Cosmetic dentist"),
        address={"full": "House 12, Road 5, Dhanmondi, Dhaka 1205", "street": "House 12, Road 5",
                 "city": "Dhaka", "postal_code": "01205", "region": "Dhaka Division",
                 "country_code": "BD"},
        location={"lat": 23.7461234567, "lng": 90.3742123456},
        phone_raw="017 1234-5678",
        website_url="https://dhakadental.com.bd/",
        rating=4.75,
        review_count=1287,
        price_level="$$",
        status_text="Open \N{DOT OPERATOR} Closes 9 PM",
        plus_code="PJ3F+CQ Dhaka",
        timezone="Asia/Dhaka",
        description="Family dentistry\nsince 1998",
        hours={"monday": ("9 AM\N{EN DASH}9 PM",), "friday": (),
               "tuesday": ("9 AM\N{EN DASH}1 PM", "3\N{EN DASH}9 PM")},
        maps_url="https://www.google.com/maps/place/?q=place_id:ChIJ0T2NLikpdTERKxE8d61aX_E",
        reservation_url="https://dhakadental.com.bd/book",
        attributes={"Payments": ("Credit cards", "bKash"), "Accessibility": ("Wheelchair",)},
    )  # fmt: skip
    return _lead(
        1,
        place,
        phone={"e164": "+8801712345678", "national": "01712-345678", "country_code": "BD",
               "line_type": "mobile", "is_valid": True},
        website_kind="site",
        website=_site("dhakadental.com.bd", title="Dhaka Dental Care | Home", contacts=contacts,
                      description="Best dentist in Dhaka",
                      tech={"cms": "wordpress", "pixels": ("google_analytics", "meta"),
                            "mobile_friendly": True, "https": True},
                      email_host="google_workspace"),
        distance_m=1234.56,
        in_area=True,
        score={"total": 87, "profile": "default",
               "parts": ({"name": "has_email", "points": 30, "reason": "official email"},
                         {"name": "rating", "points": 17, "reason": "4.8 stars"})},
    )  # fmt: skip


def _german() -> LeadView:
    place = _place(
        "Zahnarztpraxis Müller & Söhne",
        ids={"place_id": "ChIJgermanExample123", "cid": "123456789012345678"},
        primary_category="Zahnarzt",
        address={"full": "Königstraße 1, 70173 Stuttgart", "city": "Stuttgart",
                 "postal_code": "70173", "country_code": "DE"},
        location={"lat": 48.7784485, "lng": 9.1800132},
        phone_raw="+49 711 1234567",
        rating=4.0,
        review_count=0,
    )  # fmt: skip
    return _lead(
        2,
        place,
        phone={"e164": "+497111234567", "national": "0711 1234567", "country_code": "DE",
               "line_type": "fixed_line", "is_valid": True},
        website_kind="site",
        website=_site("zahnarzt-mueller.de",
                      contacts=(_contact("email", "praxis@zahnarzt-mueller.de", 0.5,
                                         flags=("own_domain",)),)),
        distance_m=0.0,
        in_area=False,
    )  # fmt: skip


def _injection() -> LeadView:
    place = _place(
        '=HYPERLINK("http://x","y")',
        ids={"place_id": "ChIJinjection"},
        primary_category="+SUM(1)",
        address={"full": "@SUM(A1)", "street": "-2+3", "city": "cmd|' /C calc'!A0"},
        location={"lat": -33.8688197, "lng": -90.4125},
        description="\t=1",
        status_text=" =1",
        plus_code="\N{FULLWIDTH EQUALS SIGN}1",
        price_level="24/7",
        rating=0.0,
    )  # fmt: skip
    return _lead(3, place, website_kind="none", distance_m=0.00001, in_area=True)


def _unknown() -> LeadView:
    return _lead(4, _place("Unknown Shop", ids={"data_id": "0x1:0x2"}))


def _mismatch() -> LeadView:
    place = _place(
        "Wrong Site Bakery",
        ids={"place_id": "ChIJmismatch"},
        website_url="https://parked.example/",
        hours={},
    )
    return _lead(
        5,
        place,
        website_kind="site",
        website=_site(
            "parked.example", mismatch=True, fetch_status="rendered", error="mismatch: name"
        ),
        in_area=True,
    )


def _social_only() -> LeadView:
    nul = "Bar\x00\x0bNa\r\nme\N{LINE SEPARATOR}end"
    place = _place(
        nul,
        ids={"place_id": "ChIJsocial", "cid": "99"},
        website_url="https://www.facebook.com/somebar",
        review_count=12,
        rating=3.25,
        attributes={"Ser\x00vice": ("Dine-in\nonly", "  "), "": ("x",)},
    )
    return _lead(6, place, website_kind="social_only", in_area=True, distance_m=99.5)


def fixture_leads() -> list[LeadView]:
    """The six golden-file leads, in a fixed order."""
    return [_full_bangla(), _german(), _injection(), _unknown(), _mismatch(), _social_only()]
