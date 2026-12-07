"""PostgreSQL test database lifecycle (05-storage.md section 14).

``LEADATLAS_TEST_DATABASE_URL`` points at an administrative database of a reachable server
(default: the compose ``db`` service). A session creates ``leadatlas_test_<8 hex>``, migrates it
with Alembic (never ``create_all``) and drops it at the end. Without a server the ``db`` tests
skip with a clear message, unless ``CI`` or ``LEADATLAS_REQUIRE_DB=1`` is set.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Coroutine, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from leadatlas.domain.settings import Settings
from leadatlas.storage.db import Database, make_engine
from leadatlas.storage.migrate import run_migrations
from leadatlas.storage.tables import metadata
from tests.fakes import FakeClock, FakeRng

DEFAULT_URL = "postgresql+asyncpg://leadatlas:leadatlas-dev-password@127.0.0.1:5432/postgres"
CONNECT_TIMEOUT_S = 2
TEST_SECRET = SecretStr("contract-test-secret-key-0123456789abcdef")


def admin_url() -> str:
    """The administrative URL used to create and drop the test database."""
    return os.environ.get("LEADATLAS_TEST_DATABASE_URL", DEFAULT_URL)


def db_required() -> bool:
    """Whether an unreachable database is an error instead of a skip."""
    return bool(os.environ.get("CI")) or os.environ.get("LEADATLAS_REQUIRE_DB") == "1"


def unreachable_message(url: str) -> str:
    """The skip message of 05 section 14."""
    parsed = make_url(url)
    return (
        f"PostgreSQL not reachable at {parsed.host}:{parsed.port}. Start it with "
        '"make db-up" (the Docker daemon must be running) or set LEADATLAS_TEST_DATABASE_URL.'
    )


def make_settings(**overrides: object) -> Settings:
    """Settings for repository tests (secret key set, defaults otherwise)."""
    fields: dict[str, object] = {"secret_key": TEST_SECRET}
    fields.update(overrides)
    return Settings.model_validate(fields)


def _admin_engine(url: str) -> AsyncEngine:
    return create_async_engine(
        url, isolation_level="AUTOCOMMIT", connect_args={"timeout": CONNECT_TIMEOUT_S}
    )


async def _probe(url: str) -> bool:
    engine = _admin_engine(url)
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT_S + 1), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # any failure (refused, timeout, auth) means "not reachable"
        return False
    finally:
        await engine.dispose()
    return True


async def _create(url: str, name: str) -> str:
    engine = _admin_engine(url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await engine.dispose()
    test_url = make_url(url).set(database=name).render_as_string(hide_password=False)
    migrator = create_async_engine(test_url)
    try:
        await run_migrations(migrator)
    finally:
        await migrator.dispose()
    return test_url


async def _drop(url: str, name: str) -> None:
    engine = _admin_engine(url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await engine.dispose()


def _blocking[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run ``coro`` to completion on a private loop in a worker thread.

    Session setup may happen while a test's event loop is already running.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def session_database() -> Iterator[str]:
    """Generator behind the session fixture: yields the migrated test database URL."""
    url = admin_url()
    if not _blocking(_probe(url)):
        if db_required():
            pytest.fail(unreachable_message(url))
        pytest.skip(unreachable_message(url))
    name = f"leadatlas_test_{uuid.uuid4().hex[:8]}"
    test_url = _blocking(_create(url, name))
    try:
        yield test_url
    finally:
        _blocking(_drop(url, name))


async def truncate_all(engine: AsyncEngine) -> None:
    """Empty every table between tests (real commits are needed for concurrency tests)."""
    names = ", ".join(t.name for t in metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


async def open_database(url: str, clock: FakeClock, **settings: object) -> AsyncIterator[Database]:
    """A truncated, ready ``Database`` on the test database; disposed afterwards."""
    cfg = make_settings(**settings)
    engine = make_engine(url, cfg)
    await truncate_all(engine)
    db = Database(engine, clock=clock, rng=FakeRng(seed=7), retry_attempts=cfg.db_retry_attempts)
    try:
        yield db
    finally:
        await db.dispose()
