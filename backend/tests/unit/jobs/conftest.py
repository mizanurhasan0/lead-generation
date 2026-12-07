"""Fixtures of the jobs unit tests: an auto-advancing ``SimClock`` per test."""

from collections.abc import AsyncIterator

import pytest

from tests.integration.pipeline.simclock import SimClock


@pytest.fixture
async def sim() -> AsyncIterator[SimClock]:
    """A fresh simulated clock; its driver is stopped after the test."""
    clock = SimClock()
    yield clock
    await clock.aclose()
