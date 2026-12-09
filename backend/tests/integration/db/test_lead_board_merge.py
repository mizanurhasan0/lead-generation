"""The board's merge rule: never lose a business or a contact."""

import json

import pytest

from leadatlas.domain import (
    ContactFlag,
    LeadBoardQuery,
    LeadBoardRow,
    LeadSourceFilter,
    OpenPlace,
    WebsiteKind,
)
from leadatlas.enrich import DefaultWebsiteClassifier, LibPhoneNormalizer
from leadatlas.opendata import OsmParser
from leadatlas.opendata.overture import Skip
from leadatlas.storage import PgLeadBoard, PgOpenPlaceRepo
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import Repositories, build_repositories
from tests.contract.repos.builders import crawl, email, located, phone
from tests.fakes import FakeClock, FakeRng
from tests.integration.db.pg import make_settings
from tests.integration.db.test_lead_board import batches, open_place

pytestmark = pytest.mark.db

BARE: dict[str, object] = {"phones": [], "emails": [], "socials": []}


def repos(db: Database, clock: FakeClock) -> Repositories:
    return build_repositories(db, make_settings(), clock, FakeRng())


def named(source_id: str, name: str, **props: object) -> OpenPlace:
    return open_place(source_id, names={"primary": name}, **(BARE | props))


async def board_of(
    db: Database, clock: FakeClock, *places: OpenPlace, query: LeadBoardQuery | None = None
) -> list[LeadBoardRow]:
    await PgOpenPlaceRepo(db, clock).replace_area("a", lambda: batches(*places))
    page = await PgLeadBoard(db, "needs_website").page(query or LeadBoardQuery())
    return list(page.rows)


def google(rows: list[LeadBoardRow]) -> LeadBoardRow:
    (row,) = [r for r in rows if r.source is LeadSourceFilter.GOOGLE]
    return row


async def test_a_shared_phone_alone_does_not_merge(db: Database, clock: FakeClock) -> None:
    await repos(db, clock).businesses.upsert(
        located("g", name="Mall Tailor"), phone(), WebsiteKind.NONE
    )
    shared = ["+8801712345678"]
    rows = await board_of(
        db,
        clock,
        named("p", "Different Pharmacy", phones=shared),
        named("b", "Different Bank", phones=shared),
    )
    assert {r.name for r in rows} == {"Mall Tailor", "Different Pharmacy", "Different Bank"}
    assert not google(rows).also_in_overture


async def test_gaps_are_filled_from_every_match(db: Database, clock: FakeClock) -> None:
    await repos(db, clock).businesses.upsert(located("g", name="Blue Cafe"), None, WebsiteKind.NONE)
    rows = await board_of(
        db,
        clock,
        named("a", "blue cafe", confidence=0.9),
        named("b", "Blue Cafe", phones=["+8801912345678"], confidence=0.8),
        named("c", "Blue-Cafe", websites=["https://bluecafe.com.bd/"], confidence=0.7),
        named("d", "BLUE CAFE", emails=["hi@bluecafe.com.bd"], confidence=0.6),
    )
    assert [r.source for r in rows] == [LeadSourceFilter.GOOGLE]
    row = rows[0]
    assert (row.phone, row.website_url, row.email) == (
        "+8801912345678",
        "https://bluecafe.com.bd/",
        "hi@bluecafe.com.bd",
    )


async def test_a_match_with_another_contact_stays_listed(db: Database, clock: FakeClock) -> None:
    await repos(db, clock).businesses.upsert(located("g", name="Blue Cafe"), None, WebsiteKind.NONE)
    rows = await board_of(
        db,
        clock,
        named("a", "Blue Cafe", phones=["+8801912345678"], confidence=0.9),
        named("b", "Blue Cafe", phones=["+8801812345678"], confidence=0.8),
    )
    assert google(rows).phone == "+8801912345678"
    assert [r.phone for r in rows if r.source is LeadSourceFilter.OVERTURE] == ["+8801812345678"]


async def test_a_social_only_lead_shows_the_known_own_site(db: Database, clock: FakeClock) -> None:
    social = "https://www.facebook.com/bluecafe"
    await repos(db, clock).businesses.upsert(
        located("g", name="Blue Cafe", website_url=social), None, WebsiteKind.SOCIAL_ONLY
    )
    site = named("a", "Blue Cafe", websites=["https://bluecafe.com.bd/"])
    rows = await board_of(db, clock, site)
    assert len(rows) == 1
    row = rows[0]
    assert (row.website_url, row.has_own_site) == ("https://bluecafe.com.bd/", True)
    assert row.social_url == social
    assert await board_of(db, clock, site, query=LeadBoardQuery(no_website=True)) == []


async def test_gap_filling_obeys_the_confidence_filter_and_keeps_unknown(
    db: Database, clock: FakeClock
) -> None:
    await repos(db, clock).businesses.upsert(located("g", name="Blue Cafe"), None, WebsiteKind.NONE)
    low = named("low", "Blue Cafe", phones=["+8801912345678"], confidence=0.2)
    unknown = named("unknown", "Blue Cafe", emails=["hi@bluecafe.com.bd"], confidence=None)
    alone = named("alone", "Elsewhere", at=(90.6, 23.9), confidence=None)
    rows = await board_of(db, clock, low, unknown, alone, query=LeadBoardQuery(min_confidence=0.7))
    assert (google(rows).phone, google(rows).email) == (None, "hi@bluecafe.com.bd")
    assert [(r.name, r.confidence) for r in rows if r.source is LeadSourceFilter.OVERTURE] == [
        ("Elsewhere", None)
    ]


async def test_punctuation_only_names_do_not_match(db: Database, clock: FakeClock) -> None:
    await repos(db, clock).businesses.upsert(located("g", name="!!!"), None, WebsiteKind.NONE)
    rows = await board_of(db, clock, named("a", "???"))
    assert {r.name for r in rows} == {"!!!", "???"}


async def test_unusable_site_emails_are_not_shown(db: Database, clock: FakeClock) -> None:
    store = repos(db, clock)
    await store.businesses.upsert(
        located("g", name="Acme"), None, WebsiteKind.SITE, website_domain="acme.example"
    )
    await store.websites.save(
        crawl(
            email("bounce@acme.example", ContactFlag.MX_FAIL, official=True),
            email("temp@mailinator.com", ContactFlag.DISPOSABLE, official=True),
        )
    )
    board = PgLeadBoard(db, "needs_website")
    page = await board.page(LeadBoardQuery())
    assert (page.rows[0].email, page.with_email) == (None, 0)
    await store.websites.save(crawl(email("hello@acme.example"), at=clock.now()))
    assert (await board.page(LeadBoardQuery())).rows[0].email == "hello@acme.example"


async def test_a_similar_name_on_a_shared_phone_is_another_business(
    db: Database, clock: FakeClock
) -> None:
    await repos(db, clock).businesses.upsert(
        located("g", name="Dr. Rahman Dental Clinic"), phone(), WebsiteKind.NONE
    )
    other = named(
        "k", "Dr. Karim Dental Clinic", phones=["+8801712345678"], emails=["k@karim.example"]
    )
    rows = await board_of(db, clock, other)
    assert {r.name for r in rows} == {"Dr. Rahman Dental Clinic", "Dr. Karim Dental Clinic"}
    assert google(rows).email is None


async def test_a_place_matching_two_leads_fills_neither(db: Database, clock: FakeClock) -> None:
    store = repos(db, clock)
    for key in ("g1", "g2"):
        await store.businesses.upsert(located(key, name="Pharmacy"), None, WebsiteKind.NONE)
    rows = await board_of(db, clock, named("p", "Pharmacy", emails=["a@pharmacy.example"]))
    assert [r.email for r in rows if r.source is LeadSourceFilter.GOOGLE] == [None, None]
    assert [r.email for r in rows if r.source is LeadSourceFilter.OVERTURE] == [
        "a@pharmacy.example"
    ]


async def test_search_finds_a_merged_lead_by_the_hidden_address(
    db: Database, clock: FakeClock
) -> None:
    await repos(db, clock).businesses.upsert(located("g", name="Blue Cafe"), None, WebsiteKind.NONE)
    place = named("a", "Blue Cafe", addresses=[{"freeform": "Road 11", "locality": "Gulshan"}])
    rows = await board_of(db, clock, place, query=LeadBoardQuery(text="gulshan"))
    assert [r.source for r in rows] == [LeadSourceFilter.GOOGLE]


@pytest.mark.parametrize(
    ("lead", "other"),
    [
        ("ভক্ত", "ভকত"),
        ("বাড়ি", "বাডি"),
        ("C++ Institute", "C Institute"),
        ("A+ Pharmacy", "A Pharmacy"),
    ],
)
async def test_marks_that_change_a_name_keep_two_businesses(
    db: Database, clock: FakeClock, lead: str, other: str
) -> None:
    await repos(db, clock).businesses.upsert(located("g", name=lead), None, WebsiteKind.NONE)
    rows = await board_of(db, clock, named("a", other))
    assert sorted(r.name for r in rows) == sorted([lead, other])


async def test_punctuation_does_not_split_a_name_and_the_hidden_one_is_searchable(
    db: Database, clock: FakeClock
) -> None:
    store = repos(db, clock)
    await store.businesses.upsert(located("g", name="Rahim's [Blue] Cafe."), None, WebsiteKind.NONE)
    rows = await board_of(
        db,
        clock,
        named("a", "rahim\u2019s blue-cafe\u0964"),
        query=LeadBoardQuery(text="blue-cafe"),
    )
    assert [r.source for r in rows] == [LeadSourceFilter.GOOGLE]


def osm(source_id: str, name: str, **tags: str) -> OpenPlace:
    """An OpenStreetMap place at the same spot as ``named`` places."""
    element = {
        "type": "node", "id": int(source_id.rsplit("/", 1)[1]), "lat": 23.7808, "lon": 90.4106,
        "tags": {"name": name, "amenity": "cafe"} | tags,
    }  # fmt: skip
    place = OsmParser(LibPhoneNormalizer(), DefaultWebsiteClassifier(), "BD").read(
        json.dumps(element)
    )
    assert not isinstance(place, Skip)
    return place


async def test_an_osm_twin_of_an_overture_place_is_hidden_when_it_adds_nothing(
    db: Database, clock: FakeClock
) -> None:
    rows = await board_of(
        db,
        clock,
        named("ov", "Blue Cafe", phones=["+8801912345678"], confidence=0.9),
        osm("osm:node/1", "Blue Cafe", phone="01912345678"),
    )
    assert [r.key for r in rows] == ["ov"]


async def test_an_osm_place_with_an_extra_contact_stays_listed(
    db: Database, clock: FakeClock
) -> None:
    rows = await board_of(
        db,
        clock,
        named("ov", "Blue Cafe", phones=["+8801912345678"], confidence=0.9),
        osm("osm:node/1", "Blue Cafe", phone="01912345678", email="cafe@blue.example"),
    )
    assert {r.key for r in rows} == {"ov", "osm:node/1"}


async def test_a_google_lead_names_the_open_source_it_matches(
    db: Database, clock: FakeClock
) -> None:
    await repos(db, clock).businesses.upsert(
        located("g", name="Green Pharmacy"), None, WebsiteKind.NONE
    )
    rows = await board_of(db, clock, osm("osm:node/2", "Green Pharmacy"))
    lead = google(rows)
    assert (lead.also_in_osm, lead.also_in_overture) == (True, False)
