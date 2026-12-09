"""The board's limits: rating, reviews, mobile number, social page and names left out."""

import pytest

from leadatlas.domain import LeadBoardQuery, PhoneLineType, PhoneNumber, WebsiteKind
from leadatlas.storage.db import Database
from tests.contract.repos.builders import located, phone
from tests.fakes import FakeClock
from tests.integration.db.test_lead_board_merge import board_of, named, repos

pytestmark = pytest.mark.db

LANDLINE = PhoneNumber(
    e164="+88029876543",
    national="02-9876543",
    country_code="BD",
    line_type=PhoneLineType.FIXED_LINE,
    is_valid=True,
)


async def seed(db: Database, clock: FakeClock) -> None:
    businesses = repos(db, clock).businesses
    leads = (
        ("a", "KFC Gulshan", 4.6, 900, phone("+8801711111111"), None),
        ("b", "Blue Cafe", 4.2, 120, LANDLINE, "https://www.facebook.com/bluecafe"),
        ("c", "Pizza Hut Banani", 3.9, 40, phone("+8801722222222"), None),
        ("d", "Star Kabab", None, None, phone("+8801733333333"), "https://www.facebook.com/star"),
    )
    for key, name, rating, reviews, number, social in leads:
        kind = WebsiteKind.SOCIAL_ONLY if social else WebsiteKind.NONE
        place = located(key, name=name, rating=rating, review_count=reviews, website_url=social)
        await businesses.upsert(place, number, kind)


async def names(db: Database, clock: FakeClock, **query: object) -> set[str]:
    rows = await board_of(
        db, clock, named("o", "Open Kitchen"), query=LeadBoardQuery.model_validate(query)
    )
    return {r.name for r in rows}


async def test_rating_and_reviews_keep_only_leads_known_to_reach_them(
    db: Database, clock: FakeClock
) -> None:
    await seed(db, clock)
    assert await names(db, clock, min_rating=4.0) == {"KFC Gulshan", "Blue Cafe"}
    assert await names(db, clock, min_reviews=100) == {"KFC Gulshan", "Blue Cafe"}
    assert await names(db, clock, min_rating=4.5, min_reviews=100) == {"KFC Gulshan"}


async def test_mobile_and_social_page(db: Database, clock: FakeClock) -> None:
    await seed(db, clock)
    assert await names(db, clock, mobile_only=True) == {
        "KFC Gulshan",
        "Pizza Hut Banani",
        "Star Kabab",
    }
    assert await names(db, clock, has_social=True) == {"Blue Cafe", "Star Kabab"}


async def test_names_are_left_out_by_any_part_of_them(db: Database, clock: FakeClock) -> None:
    await seed(db, clock)
    left = await names(db, clock, exclude="kfc, PIZZA hut")
    assert left == {"Blue Cafe", "Star Kabab", "Open Kitchen"}
    assert await names(db, clock, exclude=["100%_"]) == left | {"KFC Gulshan", "Pizza Hut Banani"}
