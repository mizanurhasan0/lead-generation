"""Reading the per-session test database from the test process.

The scenarios assert on what the product stored: businesses, cells, the job row, website profiles
and contacts. Queries are plain SQL over one async engine of the test process; every scenario
starts from empty tables (``truncate``), as the database tests of 05 section 14 do.
"""

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.engine import RowMapping, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from tests.integration.db.pg import truncate_all

CONNECT_TIMEOUT_S = 5
DEFAULT_PORT = 5432


def port_of(url: str) -> int:
    """The port of a database URL (the PostgreSQL default when it names none)."""
    return make_url(url).port or DEFAULT_PORT


class TestDatabase:
    """The per-session test database, read by a scenario while the product writes it."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._engine: AsyncEngine | None = None

    @property
    def engine(self) -> AsyncEngine:
        """The engine, created on first use."""
        if self._engine is None:
            self._engine = create_async_engine(
                self.url, connect_args={"timeout": CONNECT_TIMEOUT_S}
            )
        return self._engine

    @property
    def port(self) -> int:
        """The port of the PostgreSQL server the product will connect to."""
        return port_of(self.url)

    async def truncate(self) -> None:
        """Empty every table, so a scenario never sees rows of an earlier one."""
        await truncate_all(self.engine)

    async def count(self, sql: str, /, **params: object) -> int:
        """The first column of the first row, as a number."""
        value = await self.scalar(sql, **params)
        return int(str(value))

    async def scalar(self, sql: str, /, **params: object) -> object:
        """The first column of the first row (``None`` when the query returns nothing)."""
        async with self.engine.connect() as conn:
            return (await conn.execute(text(sql), params)).scalar()

    async def rows(self, sql: str, /, **params: object) -> Sequence[RowMapping]:
        """Every row of a query, as mappings keyed by column name."""
        async with self.engine.connect() as conn:
            return (await conn.execute(text(sql), params)).mappings().all()

    async def dispose(self) -> None:
        """Close the engine's connections."""
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
