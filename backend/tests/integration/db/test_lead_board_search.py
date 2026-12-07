"""Searching the board with plain words."""

import pytest

from leadatlas.domain import LeadBoardQuery, OpenPlace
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
