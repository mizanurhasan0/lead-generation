"""``Container``: the schema check's failures and a close that releases everything.

The database is unreachable here (loopback port 1); the container is built with the real maps
factory, which launches nothing.
"""

import traceback

import pytest

from leadatlas import bootstrap
from leadatlas.domain import StorageError
from leadatlas.storage.db import Database
from tests.unit.jobs.bootstrap_support import LEAK_SENTINEL, settings

CLOSING_ORDER = [
    "PlaywrightPageRenderer.aclose",
    "HttpSafeFetcher.aclose",
    "_closer.<locals>.aclose",  # the maps transport, then the browser manager
    "AsyncClient.aclose",
    "PgJobSignals.aclose",
    "Database.dispose",
]
"""Browsers and clients go first, the database last: nothing is still using a connection."""


async def test_check_schema_on_an_unreachable_database_is_a_storage_error() -> None:
    container = bootstrap.build_container(settings(), "api")
    try:
        with pytest.raises(StorageError) as caught:
            await container.check_schema()
    finally:
        await container.aclose()
    assert isinstance(caught.value.__cause__, OSError)  # the driver error stays the cause
    assert LEAK_SENTINEL not in "".join(traceback.format_exception(caught.value))


async def test_closers_run_newest_first() -> None:
    container = bootstrap.build_container(settings(), "worker")
    names = [getattr(closer, "__qualname__", "") for closer in reversed(container.closers)]
    await container.aclose()
    assert names == CLOSING_ORDER


async def test_aclose_closes_the_rest_even_when_one_closer_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disposed: list[int] = []

    real = Database.dispose

    async def dispose(self: Database) -> None:
        disposed.append(1)
        await real(self)

    async def boom() -> None:
        msg = "browser refused to close"
        raise RuntimeError(msg)

    monkeypatch.setattr(Database, "dispose", dispose)
    container = bootstrap.build_container(settings(), "api")
    container.closers.append(boom)  # the newest closer runs first
    with pytest.raises(RuntimeError, match="refused to close"):
        await container.aclose()
    assert disposed == [1]
    assert container.closers == []


async def test_aclose_runs_every_closer_once() -> None:
    closed: list[str] = []

    async def closer(name: str) -> None:
        closed.append(name)

    container = bootstrap.build_container(settings(), "api")
    container.closers.clear()
    container.closers.extend([lambda: closer("first"), lambda: closer("second")])
    await container.aclose()
    await container.aclose()
    assert closed == ["second", "first"]
