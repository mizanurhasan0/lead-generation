"""The API container against PostgreSQL: schema check, health, create enqueues (marker ``db``)."""

import pytest
from pydantic import SecretStr

from leadatlas.bootstrap import build_container
from leadatlas.domain import JobStatus, Settings
from tests.fakes.factories import make_job_spec
from tests.integration.db.pg import TEST_SECRET

pytestmark = pytest.mark.db


async def test_api_container_creates_and_enqueues(pg_url: str) -> None:
    cfg = Settings.model_validate({"database_url": SecretStr(pg_url), "secret_key": TEST_SECRET})
    container = build_container(cfg, "api")
    try:
        await container.check_schema()
        assert await container.worker_alive() is False
        job = await container.job_service.create(make_job_spec())
        assert job.status is JobStatus.PENDING
        assert await container.queue.has_live(f"run_job:{job.id}")
        snapshot = await container.health_service.snapshot()
        assert snapshot.database.reachable
    finally:
        await container.aclose()
