"""Migrations, model/migration parity, statement counts, streaming, purges (05 §14)."""

import json
import uuid
import warnings
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import create_async_engine

from leadatlas.domain import (
    BusinessId,
    JobStatus,
    LeadFilter,
    LeadSort,
    PageRequest,
    SchemaNotCurrentError,
    StorageError,
    WebsiteKind,
)
from leadatlas.domain.enums import ALL_ENUMS
from leadatlas.storage.db import Database
from leadatlas.storage.mappers.job import progress_to_json
from leadatlas.storage.migrate import check_schema_current, downgrade, head_revision, run_migrations
from leadatlas.storage.repositories import build_repositories
from leadatlas.storage.tables import metadata
from tests.contract.repos.builders import crawl, email, place
from tests.fakes import FakeClock, FakeRng
from tests.fakes.factories import make_job_spec, make_progress
from tests.integration.db.pg import make_settings
from tests.integration.pipeline.unmigrated import unmigrated_database

pytestmark = pytest.mark.db


async def test_migrations_roundtrip(pg_url: str) -> None:
    engine = create_async_engine(pg_url)
    try:
        await downgrade(engine, "base")
        await run_migrations(engine)
        await downgrade(engine, "base")
        await run_migrations(engine)
        await check_schema_current(engine)
    finally:
        await engine.dispose()


async def test_check_schema_behind_head_names_the_migrate_command(pg_url: str) -> None:
    """05 §11: the schema check is a ``SchemaNotCurrentError`` that names ``db migrate``."""
    async with unmigrated_database(pg_url) as url:
        engine = create_async_engine(url)
        try:
            with pytest.raises(SchemaNotCurrentError) as caught:
                await check_schema_current(engine)
            assert str(caught.value) == (
                f"database schema is at None, expected {head_revision()}; "
                "run `leadatlas db migrate`"
            )
            await run_migrations(engine)
            await check_schema_current(engine)
        finally:
            await engine.dispose()


def _diff(conn: Connection) -> list[Any]:
    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # alembic skips expression indexes with a warning
        return list(compare_metadata(ctx, metadata))


async def test_models_match_migrations(db: Database) -> None:
    async with db.engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
        checks = await conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conname = 'ck_job_status'"
            )
        )
        definition = checks.scalar_one()
    for status in JobStatus:
        assert f"'{status}'" in definition
    assert ALL_ENUMS


async def test_search_query_count(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    await repos.websites.save(crawl(email("a@acme.example")))
    for i in range(201):
        await repos.businesses.upsert(
            place(f"P{i}"), None, WebsiteKind.SITE, website_domain="acme.example"
        )
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(str(args[2]))

    event.listen(db.engine.sync_engine, "before_cursor_execute", count)
    page = await repos.businesses.search(LeadFilter(), PageRequest(limit=200))
    assert len(page.items) == 200
    assert len(statements) == 2
    statements.clear()
    await repos.businesses.search(LeadFilter(), PageRequest(limit=200, with_total=True))
    assert len([s for s in statements if not s.startswith("SET LOCAL")]) == 3
    event.remove(db.engine.sync_engine, "before_cursor_execute", count)


async def test_total_cap(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(lead_count_cap=3), clock, FakeRng())
    for i in range(5):
        await repos.businesses.upsert(place(f"P{i}"), None, WebsiteKind.NONE)
    page = await repos.businesses.search(LeadFilter(), PageRequest(limit=1, with_total=True))
    assert (page.total, page.total_is_lower_bound) == (3, True)


async def test_stream_server_side(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(db_stream_chunk_rows=100), clock, FakeRng())
    await repos.websites.save(crawl(email("a@acme.example")))
    for i in range(5000):
        await repos.businesses.upsert(
            place(f"P{i:05d}"), None, WebsiteKind.SITE, website_domain="acme.example"
        )
    leads = [lead async for lead in repos.businesses.stream(LeadFilter(sort=LeadSort.NAME))]
    assert len(leads) == 5000
    assert all(lead.website is not None and lead.website.contacts for lead in leads[:5])
    gen = repos.businesses.stream(LeadFilter())
    async for _ in gen:
        break
    await gen.aclose()  # type: ignore[attr-defined]
    assert db.engine.pool.checkedout() == 0  # type: ignore[attr-defined]


async def test_purge_business_and_job(db: Database, clock: FakeClock) -> None:
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    await repos.websites.save(crawl(email("a@acme.example")))
    a = await repos.businesses.upsert(
        place("A"), None, WebsiteKind.SITE, website_domain="acme.example"
    )
    b = await repos.businesses.upsert(
        place("B"), None, WebsiteKind.SITE, website_domain="acme.example"
    )
    assert await repos.maintenance.purge_business(a.business_id)
    assert await repos.websites.get_fresh("acme.example", 10**6) is not None  # shared
    assert await repos.maintenance.purge_business(b.business_id)
    assert await repos.websites.get_fresh("acme.example", 10**6) is None  # orphan removed
    assert not await repos.maintenance.purge_business(BusinessId(uuid.uuid4()))
    job = await repos.jobs.create(make_job_spec(), None)
    other = await repos.jobs.create(make_job_spec(), None)
    only = await repos.businesses.upsert(place("C"), None, WebsiteKind.NONE)
    shared = await repos.businesses.upsert(place("D"), None, WebsiteKind.NONE)
    for j, biz in ((job.id, only), (job.id, shared), (other.id, shared)):
        await repos.jobs.link_result(j, biz.business_id, distance_m=None, in_area=True)
    assert await repos.maintenance.purge_job(job.id, delete_businesses=True) == 1
    assert await repos.jobs.get(job.id) is None
    assert await repos.businesses.get(shared.business_id) is not None


async def test_spec_version_upgrade(db: Database, clock: FakeClock) -> None:
    spec = make_job_spec().model_dump(mode="json")
    job_id = uuid.uuid4()
    async with db.engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO job (id, name, spec, spec_version, progress, progress_updated_at,"
                " created_at) VALUES (:id, 'x', CAST(:spec AS jsonb), 1, CAST(:p AS jsonb), :t, :t)"
            ),
            {
                "id": job_id,
                "spec": json.dumps(spec),
                "p": json.dumps(progress_to_json(make_progress())),
                "t": clock.now(),
            },
        )
    repos = build_repositories(db, make_settings(), clock, FakeRng())
    job = await repos.jobs.get(job_id)  # type: ignore[arg-type]
    assert job is not None
    assert job.spec.name == make_job_spec().name


async def test_check_violation_is_storage_error(db: Database, clock: FakeClock) -> None:
    async def bad(conn: Any) -> None:
        await conn.execute(
            text(
                "INSERT INTO business (name, last_source, first_seen_at, last_seen_at, updated_at)"
                " VALUES ('', 'fast_search', :t, :t, :t)"
            ),
            {"t": clock.now()},
        )

    with pytest.raises(StorageError, match="23514"):
        await db.run(bad)
