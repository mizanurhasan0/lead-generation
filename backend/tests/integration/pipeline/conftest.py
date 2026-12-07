"""Fixtures of the pipeline tests: an auto-advancing ``SimClock`` per test."""

from collections.abc import AsyncIterator

import pytest

from tests.integration.db.fixtures import clock, db, pg_url
from tests.integration.pipeline.simclock import SimClock

__all__ = ["clock", "db", "pg_url", "sim"]


@pytest.fixture
async def sim() -> AsyncIterator[SimClock]:
    """A fresh simulated clock; its driver is stopped after the test."""
    clock = SimClock()
    yield clock
    await clock.aclose()
