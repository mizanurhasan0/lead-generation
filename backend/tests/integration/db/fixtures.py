"""Database fixtures shared by ``tests/integration/db`` and ``tests/contract/repos``."""

from collections.abc import AsyncIterator, Iterator

import pytest

from leadatlas.storage.db import Database
from tests.fakes import FakeClock
from tests.integration.db.pg import open_database, session_database


@pytest.fixture(scope="session")
def pg_url() -> Iterator[str]:
    """URL of a migrated, per-session test database (skips without PostgreSQL)."""
    yield from session_database()


@pytest.fixture
def clock() -> FakeClock:
    """The injected clock shared by a test and its repositories."""
    return FakeClock()


@pytest.fixture
async def db(pg_url: str, clock: FakeClock) -> AsyncIterator[Database]:
    """A ``Database`` on freshly truncated tables."""
    async for database in open_database(pg_url, clock):
        yield database
