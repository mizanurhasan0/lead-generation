"""Leads and queued tasks stored through the product's own repositories, without a search.

No command creates a stored export or enqueues a task yet (the Phase 2 API will), so a scenario
that needs them builds them the way the pipeline does: the repositories of ``leadatlas.storage``
on the per-session database, with the same secret key the product's processes are given.
"""

from pathlib import Path
from types import TracebackType
from typing import Self

from pydantic import SecretStr

from leadatlas.domain import (
    ExportFile,
    ExportFormat,
    ExportProfile,
    GeoPoint,
    Job,
    JobStatus,
    LeadFilter,
    Place,
    Settings,
    WebsiteKind,
)
from leadatlas.export import dedup_key
from leadatlas.jobs import PgTaskQueue
from leadatlas.jobs.tasks import TASK_RUN_EXPORT
from leadatlas.reliability import SystemClock, SystemRng
from leadatlas.storage import Repositories, build_repositories, create_database
from tests.fakes.factories import make_job_spec, make_place
from tests.integration.e2e.env import SECRET_KEY

LEAD_NAME = "E2E Lead {n}"
DHAKA_CENTER = GeoPoint(lat=23.8, lng=90.41)
DISTANCE_M = 10.0
"""Distance from the area centre given to every seeded lead (the job's own results are not read
for their distance here)."""


def place_id(n: int) -> str:
    """A distinct place id for the ``n``-th seeded lead."""
    return f"ChE2E{n:018d}"


def place(n: int) -> Place:
    """A valid place inside the default job area, with no phone and no website."""
    return make_place(
        place_id(n), name=LEAD_NAME.format(n=n), location=DHAKA_CENTER, primary_category="Cafe"
    )


class Store:
    """The product's database, repositories and queue, used by the test process."""

    def __init__(self, database_url: str, tmp: Path) -> None:
        self.settings = Settings.model_validate(
            {
                "database_url": SecretStr(database_url),
                "secret_key": SecretStr(SECRET_KEY),
                "export_dir": tmp / "exports",
            }
        )
        self.clock = SystemClock()
        self.db = create_database(self.settings, self.clock, SystemRng())
        self.repos: Repositories = build_repositories(
            self.db, self.settings, self.clock, SystemRng()
        )
        self.queue = PgTaskQueue(
            self.db,
            self.clock,
            visibility_timeout_s=self.settings.queue_visibility_timeout_s,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.db.dispose()


async def seed_leads(store: Store, count: int) -> Job:
    """A finished job whose in-area results are ``count`` distinct leads (no website, no phone)."""
    jobs = store.repos.jobs
    job = await jobs.create(make_job_spec(name="Seeded leads"), None)
    for n in range(count):
        result = await store.repos.businesses.upsert(place(n), None, WebsiteKind.NONE)
        linked = await jobs.link_result(
            job.id, result.business_id, distance_m=DISTANCE_M, in_area=True
        )
        assert linked, "every seeded lead is new to its job"
    pending, running = frozenset({JobStatus.PENDING}), frozenset({JobStatus.RUNNING})
    assert await jobs.transition(job.id, expected=pending, to=JobStatus.RUNNING)
    assert await jobs.transition(job.id, expected=running, to=JobStatus.COMPLETED)
    return job


async def request_export(
    store: Store, flt: LeadFilter, fmt: ExportFormat, profile: ExportProfile = ExportProfile.FULL
) -> ExportFile:
    """Store a ``PENDING`` export and enqueue the ``run_export`` task that produces its file."""
    record = await store.repos.exports.create(flt, fmt, profile, None)
    key = dedup_key(TASK_RUN_EXPORT, record.id)
    await store.queue.enqueue(TASK_RUN_EXPORT, {"export_id": str(record.id)}, dedup_key=key)
    return record
