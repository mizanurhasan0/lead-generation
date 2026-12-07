"""``PgJobSignals`` over a real ``LISTEN`` connection (marker ``db``)."""

import asyncio
import uuid

import asyncpg  # type: ignore[import-untyped]  # asyncpg ships no type stubs
import pytest
from sqlalchemy import make_url

from leadatlas.domain import JobId, JobStatus
from leadatlas.jobs import PgJobSignals
from leadatlas.jobs.events import status_signal
from leadatlas.storage.db import Database
from tests.fakes import FakeClock

pytestmark = pytest.mark.db

JOB = JobId(uuid.UUID(int=5))


async def test_publish_reaches_subscriber(db: Database, clock: FakeClock, pg_url: str) -> None:
    dsn = make_url(pg_url).set(drivername="postgresql").render_as_string(hide_password=False)

    async def connect() -> asyncpg.Connection:
        return await asyncpg.connect(dsn)

    signals = PgJobSignals(db, clock, connect)
    stream = signals.subscribe(JOB)
    pending = asyncio.ensure_future(anext(stream))
    await signals.wait_listening()
    await signals.publish(status_signal(JobId(uuid.UUID(int=6)), JobStatus.RUNNING, None, None))
    await signals.publish(status_signal(JOB, JobStatus.COMPLETED, None, None))
    received = await asyncio.wait_for(pending, timeout=10)
    assert received.job_id == JOB
    assert received.data["status"] == "completed"
    await stream.aclose()
    await signals.aclose()
