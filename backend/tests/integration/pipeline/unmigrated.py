"""A database that exists but was never migrated: the "schema behind head" case (05 §11).

The session database is always at head, so this helper creates one more uniquely named database
on the same server for a single test and drops it afterwards.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.db.pg import CONNECT_TIMEOUT_S, admin_url


@asynccontextmanager
async def unmigrated_database(pg_url: str) -> AsyncIterator[str]:
    """The URL of a fresh, empty database on the test server; dropped when the block ends."""
    name = f"leadatlas_unmigrated_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(
        admin_url(), isolation_level="AUTOCOMMIT", connect_args={"timeout": CONNECT_TIMEOUT_S}
    )
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
        try:
            yield make_url(pg_url).set(database=name).render_as_string(hide_password=False)
        finally:
            async with admin.connect() as conn:
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await admin.dispose()


@contextmanager
def unmigrated_database_blocking(pg_url: str) -> Iterator[str]:
    """The same database for a synchronous test (the CLI's ``CliRunner`` owns the event loop).

    The generator stays suspended on a private loop that is only closed at the end: closing it
    earlier would finalise the generator, which drops the database at once.
    """
    inner = unmigrated_database(pg_url)
    loop = asyncio.new_event_loop()
    url = loop.run_until_complete(inner.__aenter__())
    try:
        yield url
    finally:
        try:
            loop.run_until_complete(inner.__aexit__(None, None, None))
        finally:
            loop.close()
