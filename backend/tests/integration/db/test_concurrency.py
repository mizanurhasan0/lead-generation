"""Concurrency against real PostgreSQL: upserts of one place, cell claims (05 §14)."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from leadatlas.domain import BusinessId, CellStatus, NotFound, WebsiteKind
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import build_repositories
from tests.contract.repos.builders import located, place
from tests.fakes import FakeClock, FakeRng
from tests.fakes.factories import make_cell, make_job_spec
from tests.integration.db.pg import make_settings

pytestmark = pytest.mark.db


async def _scalar(db: Database, sql: str) -> object:
    async with db.engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar_one()


async def test_concurrent_upsert_same_place(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    results = await asyncio.gather(
        *(repos.businesses.upsert(place("P1"), None, WebsiteKind.NONE) for _ in range(20))
    )
    assert len({r.business_id for r in results}) == 1
    assert sum(r.created for r in results) == 1
    assert await _scalar(db, "SELECT count(*) FROM business") == 1
    assert await _scalar(db, "SELECT seen_count FROM business") == 20


async def test_concurrent_upsert_disjoint_ids(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    await asyncio.gather(
        repos.businesses.upsert(located(None, cid="111"), None, WebsiteKind.NONE),
        repos.businesses.upsert(located("P1"), None, WebsiteKind.NONE),
    )
    assert await _scalar(db, "SELECT count(*) FROM business") == 1
    assert await _scalar(db, "SELECT place_id || '/' || cid FROM business") == "P1/111"


async def test_upsert_create_and_noop_seen_count(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    await repos.businesses.upsert(place("P1"), None, WebsiteKind.NONE)
    again = await repos.businesses.upsert(place("P1"), None, WebsiteKind.NONE)
    assert again.changed_fields == frozenset()
    assert await _scalar(db, "SELECT seen_count FROM business") == 2
    for column in ("place_id", "cid", "data_id"):
        dupes = f"SELECT count(*) FROM (SELECT {column} FROM business WHERE {column} IS NOT NULL GROUP BY 1 HAVING count(*) > 1) d"  # noqa: E501, S608 - constant column names
        assert await _scalar(db, dupes) == 0


async def test_concurrent_claim_cells(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    job = await repos.jobs.create(make_job_spec(), None)
    await repos.jobs.add_cells(job.id, "dentist", [make_cell(f"c{i}") for i in range(100)])
    claimed: list[str] = []

    async def worker() -> None:
        while (got := await repos.jobs.claim_next_cell(job.id)) is not None:
            claimed.append(got[1].id)
            await repos.jobs.finish_cell(
                job.id, "dentist", got[1].id, CellStatus.DONE, found=0, new=0
            )

    await asyncio.gather(*(worker() for _ in range(8)))
    assert sorted(claimed) == sorted(f"c{i}" for i in range(100))
    counts = await repos.jobs.get_counts(job.id)
    assert counts.cell_count(CellStatus.DONE) == 100


async def test_concurrent_add_cells_distinct_ordinals(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    job = await repos.jobs.create(make_job_spec(), None)
    await asyncio.gather(
        *(
            repos.jobs.add_cells(job.id, f"k{n}", [make_cell(f"c{i}") for i in range(10)])
            for n in range(5)
        )
    )
    distinct = await _scalar(db, "SELECT count(DISTINCT ordinal) FROM job_cell")
    assert distinct == 50


async def test_claim_skips_locked(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    job = await repos.jobs.create(make_job_spec(), None)
    await repos.jobs.add_cells(job.id, "dentist", [make_cell("a"), make_cell("b")])
    async with db.engine.connect() as conn, conn.begin():
        await conn.execute(
            text("SELECT id FROM job_cell WHERE cell_id = 'a' FOR UPDATE"),
        )
        got = await asyncio.wait_for(repos.jobs.claim_next_cell(job.id), timeout=2)
        assert got is not None
        assert got[1].id == "b"


async def test_link_result_unknown_business(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    job = await repos.jobs.create(make_job_spec(), None)
    with pytest.raises(NotFound):
        await repos.jobs.link_result(
            job.id, BusinessId(uuid.uuid4()), distance_m=None, in_area=True
        )
