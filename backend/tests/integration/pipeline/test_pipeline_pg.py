"""The whole pipeline over the PostgreSQL repositories (marker ``db``)."""

import pytest

from leadatlas.domain import CellStatus, JobId, JobStatus, LeadFilter, StopReason
from leadatlas.storage import build_repositories
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import Repositories
from tests.fakes import FakeRng
from tests.integration.db.pg import make_settings
from tests.integration.pipeline.fakes import ScriptCollector, clean, places_for
from tests.integration.pipeline.harness import Harness, spec
from tests.integration.pipeline.simclock import IoClock

pytestmark = pytest.mark.db

SETTINGS = make_settings(cancel_poll_interval_s=1000)
"""The cancel watcher would otherwise poll in a tight loop on the instant clock."""

SITE = {"website_url": "https://acme.example/", "phone_raw": "01712345678"}


class Crash(BaseException):
    """Stands in for ``kill -9`` (no handler in the runner catches it)."""


@pytest.fixture
def io() -> IoClock:
    """Real database I/O: ``SimClock`` cannot tell an idle loop from one waiting on a socket."""
    return IoClock()


def harness(db: Database, io: IoClock, collector: ScriptCollector) -> Harness:
    repos: Repositories = build_repositories(db, SETTINGS, io, FakeRng(seed=3))
    return Harness.build(io, collector=collector, repos=repos, settings=SETTINGS)


async def lead_count(h: Harness, job_id: JobId) -> int:
    return len([lead async for lead in h.deps.businesses.stream(LeadFilter(job_id=job_id))])


async def test_full_pipeline_on_postgres(db: Database, io: IoClock) -> None:
    collector = ScriptCollector(io, default=lambda q: clean(*places_for(q.cell, 3, **SITE)))
    h = harness(db, io, collector)
    cell5 = (await h.initial_cells())[5]
    collector.script["c5"] = [clean(*places_for(cell5, 10, **SITE), saturated=True)]
    job = await h.run(spec(collect_mode="hybrid", enrich_mode="key_pages"))
    assert job.status is JobStatus.COMPLETED
    assert job.progress.cells_total == 13
    assert (await h.statuses(job.id))["c5"] is CellStatus.SPLIT
    assert await lead_count(h, job.id) == 46  # 8 cells x 3, c5 10, four children x 3
    assert len(h.crawler.calls) == 1
    assert job.progress.places_found == 46  # 8 cells x 3, c5 10, four children x 3


async def test_crash_and_resume_on_postgres(db: Database, io: IoClock) -> None:
    collector = ScriptCollector(io, default=lambda q: clean(*places_for(q.cell, 2)))
    h = harness(db, io, collector)
    cell3 = (await h.initial_cells())[3]
    collector.script["c3"] = [Crash(), clean(*places_for(cell3, 2))]
    job = await h.create()
    with pytest.raises((Crash, BaseExceptionGroup)):
        await h.runner.run(job.id)
    assert (await h.job(job.id)).status is JobStatus.RUNNING
    await h.runner.run(job.id)
    done = await h.job(job.id)
    assert done.status is JobStatus.COMPLETED
    assert await lead_count(h, job.id) == 18
    assert len(collector.calls_for("c0")) == 1


async def test_max_results_on_postgres(db: Database, io: IoClock) -> None:
    collector = ScriptCollector(io, default=lambda q: clean(*places_for(q.cell, 4)))
    h = harness(db, io, collector)
    job = await h.run(spec(max_results=10))
    assert job.stop_reason is StopReason.MAX_RESULTS
    assert (await h.deps.jobs.get_counts(job.id)).results_in_area == 10
    assert await h.count(job.id, CellStatus.SKIPPED) == 6
