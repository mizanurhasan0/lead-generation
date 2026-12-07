"""Searching the board with plain words."""

import pytest

from leadatlas.domain import LeadBoardQuery, LeadBoardSort, OpenPlace, area_by_key
from leadatlas.storage import PgLeadBoard, PgOpenPlaceRepo
from leadatlas.storage.db import Database
from tests.fakes import FakeClock
from tests.integration.db.test_lead_board import batches
from tests.integration.db.test_lead_board_merge import named

pytestmark = pytest.mark.db


def kind(source_id: str, category: str) -> OpenPlace:
    taxonomy = {"primary": category, "hierarchy": ["services_and_business"]}
    address = [{"freeform": "Road 11", "locality": "Gulshan"}]
    return named(source_id, source_id, taxonomy=taxonomy, addresses=address)


async def board_with(db: Database, clock: FakeClock, *places: OpenPlace) -> PgLeadBoard:
    await PgOpenPlaceRepo(db, clock).replace_area("a", lambda: batches(*places))
    return PgLeadBoard(db, "needs_website")


async def test_plain_words_filter_by_category_and_report_what_matched(
    db: Database, clock: FakeClock
) -> None:
    places = (
        kind("a", "software_development"),
        kind("b", "information_technology_company"),
        kind("c", "thai_restaurant"),
        kind("d", "barber"),
    )
    board = await board_with(db, clock, *places)
    page = await board.page(LeadBoardQuery(category="software firm"))
    assert {r.name for r in page.rows} == {"a", "b"}
    assert {c.name for c in page.categories} == {
        "software development",
        "information technology company",
    }
    narrowed = await board.page(
        LeadBoardQuery(category="software firm", only="software development")
    )
    assert [r.name for r in narrowed.rows] == ["a"]
    assert len(narrowed.categories) == 2
    assert (await board.page(LeadBoardQuery(category="resturants"))).total == 1
    assert (await board.page(LeadBoardQuery(category="bar"))).total == 0
    assert (await board.page(LeadBoardQuery(category="c++ (x"))).total == 0
    assert (await board.page(LeadBoardQuery(category="!!!"))).total == 0
    assert (await board.page(LeadBoardQuery(text="gulshan road"))).total == 4
    assert (await board.page(LeadBoardQuery(text="gulshan banani"))).total == 0


def placed(source_id: str, address: str, at: tuple[float, float], **props: object) -> OpenPlace:
    """A pharmacy at ``at`` (longitude, latitude) with ``address`` as its street line."""
    taxonomy = {"primary": "pharmacy", "hierarchy": ["health_and_medical"]}
    lines = [{"freeform": address, "locality": "Dhaka"}]
    return named(source_id, source_id, taxonomy=taxonomy, addresses=lines, at=at, **props)


async def test_areas_match_by_address_or_radius_and_sort_by_distance(
    db: Database, clock: FakeClock
) -> None:
    gulshan, banani = area_by_key("gulshan"), area_by_key("banani")
    assert gulshan is not None
    assert banani is not None
    places = (
        placed("named", "Road 11, Gulshan-2", (90.50, 23.70)),  # far away, but says Gulshan
        placed("bangla", "রোড ৫, গুলশানে", (90.50, 23.70)),
        placed("close", "House 4, Road 7", (gulshan.lng + 0.002, gulshan.lat)),  # about 200 m
        placed("centre", "House 9, Road 2", (gulshan.lng, gulshan.lat)),
        placed("banani", "Road 11, Banani", (banani.lng, banani.lat)),
        placed("far", "Uttara Sector 7", (90.39, 23.87)),
        placed(
            "site",
            "Road 3, Gulshan",
            (gulshan.lng, gulshan.lat),
            websites=["https://gulshanpharma.com.bd/"],
        ),
    )
    board = await board_with(db, clock, *places)
    query = LeadBoardQuery(areas=("gulshan",), sort=LeadBoardSort.DISTANCE)
    page = await board.page(query)
    assert [r.name for r in page.rows][:3] in (
        ["centre", "site", "close"],
        ["site", "centre", "close"],
    )
    assert {r.name for r in page.rows} == {"named", "bangla", "close", "centre", "site"}
    distances = [r.distance_km for r in page.rows if r.distance_km is not None]
    assert len(distances) == len(page.rows)
    assert distances == sorted(distances)
    assert distances[0] == 0.0
    assert 0.15 < distances[2] < 0.25
    both = await board.page(LeadBoardQuery(areas=("gulshan", "banani")))
    assert "banani" in {r.name for r in both.rows}
    with_site = await board.page(LeadBoardQuery(areas=("gulshan",), has_website=True))
    assert [r.name for r in with_site.rows] == ["site"]
    without = await board.page(LeadBoardQuery(areas=("gulshan",), no_website=True))
    assert "site" not in {r.name for r in without.rows}
    plain = await board.page(LeadBoardQuery(text="pharmacy"))
    assert plain.total == len(places), "a free word also finds the kind of business"
    assert all(r.distance_km is None for r in plain.rows)


async def test_a_known_kind_takes_other_words_from_the_name(db: Database, clock: FakeClock) -> None:
    board = await board_with(
        db, clock, kind("Chinese Garden", "restaurant"), kind("x", "restaurant")
    )
    page = await board.page(LeadBoardQuery(category="chinese restaurant"))
    assert [r.name for r in page.rows] == ["Chinese Garden"]
    assert (await board.page(LeadBoardQuery(category="chinese"))).total == 0
