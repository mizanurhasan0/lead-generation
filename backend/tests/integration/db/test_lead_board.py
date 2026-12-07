"""Open-data import and the combined lead board on PostgreSQL."""

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from leadatlas.bootstrap import open_lead_board, open_overture_import
from leadatlas.domain import (
    BBoxLocation,
    LeadBoardQuery,
    LeadBoardSort,
    LeadSourceFilter,
    OpenDataUnavailable,
    OpenPlace,
    WebsiteKind,
)
from leadatlas.storage import PgLeadBoard, PgOpenPlaceRepo
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import build_repositories
from tests.contract.repos.builders import located, phone
from tests.fakes import FakeClock, FakeRng
from tests.integration.db.pg import make_settings
from tests.unit.opendata.samples import feature, parser

pytestmark = pytest.mark.db


def open_place(source_id: str, **props: object) -> OpenPlace:
    place = parser().parse_line(feature(source_id, **props))
    assert place is not None
    return place


def batches(*places: OpenPlace) -> Iterator[Sequence[OpenPlace]]:
    yield list(places)


async def seed(db: Database, clock: FakeClock) -> PgLeadBoard:
    """One Google lead with a phone, one without; four open places, two of them the same."""
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    await repos.businesses.upsert(
        located("g1", name="Sample Kitchen", rating=4.5), phone(), WebsiteKind.NONE
    )
    far = {"lat": 23.90, "lng": 90.50}
    await repos.businesses.upsert(
        located("g2", name="Blue-Cafe", location=far), None, WebsiteKind.NONE
    )
    places = (
        open_place("same-phone"),
        open_place(
            "same-name",
            names={"primary": "blue cafe"},
            at=(90.5001, 23.9001),
            phones=["+8801912345678"],
            websites=["https://bluecafe.com.bd/"],
        ),
        open_place("far-same-phone", at=(90.9, 24.5), confidence=0.5),
        open_place("new", names={"primary": "100% New"}, phones=["+8801812345678"], emails=[]),
    )
    await PgOpenPlaceRepo(db, clock).replace_area("dhaka", lambda: batches(*places))
    return PgLeadBoard(db, "needs_website")


async def test_duplicates_merge_and_fill_gaps(db: Database, clock: FakeClock) -> None:
    board = await seed(db, clock)
    page = await board.page(LeadBoardQuery())
    rows = {r.name: r for r in page.rows}
    assert set(rows) == {"Sample Kitchen", "Blue-Cafe", "100% New"}
    assert page.total == 4  # two Google leads, "new" and the far branch
    google = [r for r in page.rows if r.source is LeadSourceFilter.GOOGLE]
    assert all(r.also_in_overture for r in google)
    assert rows["Blue-Cafe"].phone == "+8801912345678"
    assert rows["Blue-Cafe"].website_url == "https://bluecafe.com.bd/"
    assert rows["Blue-Cafe"].has_own_site


async def test_filters_counts_and_paging(db: Database, clock: FakeClock) -> None:
    board = await seed(db, clock)
    no_site = await board.page(LeadBoardQuery(no_website=True, has_phone=True))
    assert "Blue-Cafe" not in {r.name for r in no_site.rows}
    assert (no_site.total, no_site.with_phone, no_site.no_website) == (3, 3, 3)
    only_open = await board.page(
        LeadBoardQuery(source=LeadSourceFilter.OVERTURE, min_confidence=0.7)
    )
    assert [r.name for r in only_open.rows] == ["100% New"]
    assert (await board.page(LeadBoardQuery(text="100%"))).total == 1
    assert (await board.page(LeadBoardQuery(text="1_0"))).total == 0
    assert (await board.page(LeadBoardQuery(category="'; DROP TABLE business;--"))).total == 0
    second = await board.page(LeadBoardQuery(limit=1, offset=1, sort=LeadBoardSort.RATING))
    assert (len(second.rows), second.total) == (1, 4)
    streamed = [part async for part in board.stream(LeadBoardQuery(limit=1), batch=3)]
    assert [len(part) for part in streamed] == [3, 1]
    assert "thai restaurant" in await board.categories()


async def test_replace_is_per_area_and_never_wipes_on_empty(db: Database, clock: FakeClock) -> None:
    board = await seed(db, clock)
    repo = PgOpenPlaceRepo(db, clock)
    query = LeadBoardQuery(source=LeadSourceFilter.OVERTURE)
    with pytest.raises(OpenDataUnavailable):
        await repo.replace_area("dhaka", lambda: iter(()))
    assert (await board.page(query)).total == 2
    await repo.replace_area("dhaka", lambda: batches(open_place("only")))
    assert (await board.page(LeadBoardQuery())).total == 2  # "only" matches a Google lead
    assert (await board.page(query)).total == 0


async def test_import_from_a_file_and_score(
    db: Database, clock: FakeClock, pg_url: str, tmp_path: Path
) -> None:
    await seed(db, clock)
    path = tmp_path / "p.geojsonseq"
    path.write_text(feature("f1", names={"primary": "From File"}, phones=[]), encoding="utf-8")
    settings = make_settings(database_url=pg_url)
    box = BBoxLocation.model_validate(
        {"bbox": {"min_lat": 23.7, "min_lng": 90.3, "max_lat": 23.9, "max_lng": 90.5}}
    )
    async with open_overture_import(settings) as importer:
        result = await importer.run(box, file=path, data_dir=tmp_path)
    assert (result.places, result.file) == (1, path)
    async with open_lead_board(settings) as board:
        assert await board.score_google_leads() == 2
        page = await board.page(LeadBoardQuery(source=LeadSourceFilter.GOOGLE))
        assert all(r.score is not None and r.score_reasons for r in page.rows)
