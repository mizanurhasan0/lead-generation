"""The shared repository contract suite runs every test against both implementations.

``memory``: the in-memory fakes of ``tests/fakes/repos.py``. ``sql``: the PostgreSQL repositories
(marked ``db``; skipped with a message when no database is reachable).
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import cast

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncConnection

from leadatlas.domain import ExportFile, ExportId, ExportStatus, NotFound
from leadatlas.storage.db import Database
from leadatlas.storage.repositories import Repositories, build_repositories
from leadatlas.storage.tables import ExportFileRow
from tests.fakes import FakeClock, FakeRng
from tests.fakes.repos import InMemoryExportRepo, in_memory_repositories
from tests.integration.db.fixtures import clock, pg_url
from tests.integration.db.pg import make_settings, open_database

__all__ = ["clock", "pg_url"]

ExportStatusWrite = Callable[[ExportId, ExportStatus], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Harness:
    """What a contract test gets: the implementation name, its clock and its repositories.

    ``set_export_status`` gives an export a status that no repository method writes (Phase 1
    never writes ``expired``; the sweep deletes expired rows), straight in the store.
    """

    kind: str
    clock: FakeClock
    repos: Repositories
    set_export_status: ExportStatusWrite


def _memory_status_writer(repos: Repositories) -> ExportStatusWrite:
    store = cast(InMemoryExportRepo, repos.exports).exports

    async def write(export_id: ExportId, status: ExportStatus) -> None:
        if export_id not in store:
            msg = f"no export {export_id}"
            raise NotFound(msg)
        fields = {**store[export_id].model_dump(), "status": status}
        store[export_id] = ExportFile.model_validate(fields)

    return write


def _sql_status_writer(database: Database) -> ExportStatusWrite:
    async def write(export_id: ExportId, status: ExportStatus) -> None:
        stmt = update(ExportFileRow).where(ExportFileRow.id == export_id).values(status=str(status))

        async def tx(conn: AsyncConnection) -> None:
            await conn.execute(stmt)

        await database.run(tx)

    return write


@pytest.fixture(params=["memory", pytest.param("sql", marks=pytest.mark.db)])
async def harness(request: pytest.FixtureRequest, clock: FakeClock) -> AsyncIterator[Harness]:
    """Repositories of one implementation on empty state."""
    if request.param == "memory":
        repos = in_memory_repositories(clock)
        yield Harness("memory", clock, repos, _memory_status_writer(repos))
        return
    url = request.getfixturevalue("pg_url")
    async for database in open_database(url, clock):
        repos = build_repositories(database, make_settings(), clock, FakeRng(seed=3))
        yield Harness("sql", clock, repos, _sql_status_writer(database))
