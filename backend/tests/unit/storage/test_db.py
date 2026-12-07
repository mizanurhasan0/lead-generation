"""``Database.run`` retries and error translation; migrations rendered offline; wiring.

The connection tests talk to loopback port 1, which refuses at once; nothing sleeps, nothing
leaves the machine.
"""

import io
import socket
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, redirect_stdout
from typing import Any, cast

import asyncpg  # type: ignore[import-untyped]  # asyncpg ships no type stubs
import pytest
from alembic import command
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from leadatlas.domain import ConfigError, NotFound, StorageError
from leadatlas.domain.settings import Settings
from leadatlas.storage import create_database
from leadatlas.storage.db import Database, QueryTimeoutError, async_url, sqlstate
from leadatlas.storage.migrate import alembic_config, head_revision, upgrade_sql
from leadatlas.storage.repositories import build_repositories
from tests.fakes import FakeClock, FakeRng


class _DriverError(Exception):
    def __init__(self, code: str | None) -> None:
        super().__init__(code)
        self.sqlstate = code


def db_error(code: str | None, *, invalidated: bool = False) -> DBAPIError:
    return DBAPIError("SELECT 1", {}, _DriverError(code), connection_invalidated=invalidated)


class FakeConn:
    """Mirrors ``AsyncConnection`` as ``storage.db.connected`` uses it: closed by ``close()``."""

    def __init__(self, engine: "FakeEngine") -> None:
        self.engine = engine
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    async def execution_options(self, **options: Any) -> "FakeConn":
        self.engine.options.append(options)
        return self

    @asynccontextmanager
    async def begin(self) -> AsyncIterator[None]:
        yield

    async def execute(self, stmt: Any) -> None:
        self.engine.statements.append(str(stmt))


class FakeEngine:
    def __init__(self) -> None:
        self.options: list[dict[str, Any]] = []
        self.statements: list[str] = []
        self.connections: list[FakeConn] = []
        self.disposed = False

    async def connect(self) -> FakeConn:
        """Like ``AsyncEngine.connect()`` awaited: a started connection."""
        conn = FakeConn(self)
        self.connections.append(conn)
        return conn

    async def dispose(self) -> None:
        self.disposed = True


def database(retries: int = 3) -> tuple[Database, FakeEngine, FakeClock]:
    engine = FakeEngine()
    clock = FakeClock()
    rng = FakeRng.scripted(uniform=[1.0] * 10)
    return (
        Database(cast(AsyncEngine, engine), clock=clock, rng=rng, retry_attempts=retries),
        engine,
        clock,
    )


def failing(*errors: BaseException) -> Callable[[AsyncConnection], Awaitable[str]]:
    queue = list(errors)

    async def fn(conn: AsyncConnection) -> str:
        del conn
        if queue:
            raise queue.pop(0)
        return "ok"

    return fn


@pytest.mark.parametrize("code", ["40001", "40P01", "55P03"])
async def test_retry_policy_always(code: str) -> None:
    db, _, clock = database()
    assert await db.run(failing(db_error(code), db_error(code))) == "ok"
    assert clock.sleeps == [0.05, 0.2]
    with pytest.raises(StorageError) as info:
        await db.run(failing(*(db_error(code) for _ in range(4))))
    assert isinstance(info.value.__cause__, DBAPIError)


async def test_retry_policy_conditional() -> None:
    db, _, clock = database()
    with pytest.raises(StorageError):
        await db.run(failing(db_error("23505")))
    assert await db.run(failing(db_error("23505")), retry_unique=True) == "ok"
    assert await db.run(failing(db_error("08006"))) == "ok"
    assert await db.run(failing(OSError("reset"))) == "ok"
    assert await db.run(failing(db_error(None, invalidated=True))) == "ok"
    with pytest.raises(StorageError):
        await db.run(failing(db_error("57P01")), idempotent=False)
    with pytest.raises(QueryTimeoutError):
        await db.run(failing(db_error("57014")))
    with pytest.raises(NotFound):
        await db.run(failing(db_error("23503")))
    with pytest.raises(StorageError, match="23514"):
        await db.run(failing(db_error("23514")))
    assert len(clock.sleeps) == 4
    with pytest.raises(NotFound):  # domain errors pass through untouched
        await db.run(failing(NotFound("x")))


async def test_every_path_closes_its_connection() -> None:
    """The connection is opened in one place and handed back on success, error and snapshot."""
    db, engine, _ = database(retries=0)
    with pytest.raises(StorageError):
        await db.run(failing(db_error("23505")))  # a statement error after the connection opened
    assert [conn.closed for conn in engine.connections] == [True]
    async with db.snapshot() as conn:
        assert not cast(FakeConn, conn).closed
    assert [conn.closed for conn in engine.connections] == [True, True]


async def test_options_snapshot_dispose() -> None:
    db, engine, _ = database()
    await db.run(failing(), isolation="REPEATABLE READ", read_only=True)
    assert engine.options[-1] == {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
    async with db.snapshot() as conn:
        assert conn is not None
    assert "idle_in_transaction_session_timeout = 0" in engine.statements[-1]
    with pytest.raises(StorageError):
        async with db.snapshot():
            raise db_error("XX000")
    await db.dispose()
    assert engine.disposed
    assert db.engine is cast(AsyncEngine, engine)
    assert sqlstate(ValueError()) is None


def test_create_database_and_wiring() -> None:
    with pytest.raises(ConfigError):
        create_database(Settings(), FakeClock(), FakeRng())
    settings = Settings(
        database_url=SecretStr("postgresql://u:p@localhost/x"), secret_key=SecretStr("s" * 40)
    )
    db = create_database(settings, FakeClock(), FakeRng())
    assert db.engine.url.drivername == "postgresql+asyncpg"
    repos = build_repositories(db, settings, FakeClock(), FakeRng())
    assert repos.jobs is not None
    assert async_url("postgres://h/db") == "postgresql+asyncpg://h/db"
    assert async_url("postgresql+asyncpg://h/db") == "postgresql+asyncpg://h/db"


def test_migrations_render_offline() -> None:
    assert head_revision() == "0003_open_confidence"
    cfg = alembic_config("postgresql+asyncpg://u:p@localhost/x")
    out = io.StringIO()
    cfg.output_buffer = out
    with redirect_stdout(io.StringIO()):
        command.upgrade(cfg, "head", sql=True)
        command.downgrade(cfg, "head:base", sql=True)
    sql = out.getvalue()
    assert "CREATE EXTENSION IF NOT EXISTS pg_trgm" in sql
    assert "CREATE UNIQUE INDEX uq_business_fingerprint_idless" in sql
    assert "GENERATED ALWAYS AS" in sql
    assert "DROP TABLE business" in sql


# ------------------------------------------------------------------ connections (05 section 10)


PASSWORD = "db-password-sentinel"  # noqa: S105 - test credential
PORT_1 = f"postgresql+asyncpg://u:{PASSWORD}@127.0.0.1:1/none"
"""A database URL for the loopback port that refuses every connection at once."""


def pointing(**overrides: object) -> Settings:
    """Settings for ``database_url``, with retries off so that nothing ever sleeps."""
    fields: dict[str, object] = {
        "database_url": SecretStr(PORT_1),
        "secret_key": SecretStr("s" * 40),
        "db_retry_attempts": 0,
    }
    fields.update(overrides)
    return Settings.model_validate(fields)


def text_of(exc: BaseException) -> str:
    """The exception with its whole cause chain, as a ``-v`` traceback would print it."""
    return "".join(traceback.format_exception(exc))


async def test_closed_port_is_a_storage_error() -> None:
    clock = FakeClock()
    db = create_database(pointing(db_connect_timeout_s=0.5), clock, FakeRng())
    with pytest.raises(StorageError) as caught:
        await db.run(failing())
    assert isinstance(caught.value.__cause__, OSError)  # the driver's own refusal
    assert clock.sleeps == []  # retries are off: one attempt, no wait
    await db.dispose()


async def test_connect_timeout_setting_reaches_the_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    async def refuse(*args: object, **kwargs: object) -> None:
        del args
        seen.update(kwargs)
        msg = "connection refused"
        raise ConnectionRefusedError(msg)

    monkeypatch.setattr(asyncpg, "connect", refuse)
    db = create_database(pointing(db_connect_timeout_s=2.5), FakeClock(), FakeRng())
    with pytest.raises(StorageError):
        await db.run(failing())
    assert seen["timeout"] == 2.5


@pytest.mark.parametrize(
    "url",
    [
        PORT_1 + "?bogus=1",  # an unknown connect argument: TypeError in the driver
        f"postgresql+asyncpg://u:{PASSWORD}@127.0.0.1:99999/none",  # a port out of range
    ],
)
async def test_url_the_driver_cannot_use_is_a_storage_error_at_connect_time(url: str) -> None:
    """A malformed URL reaches the driver as a plain Python error when a connection is opened."""
    clock = FakeClock()
    settings = pointing(database_url=SecretStr(url))
    db = create_database(settings, clock, FakeRng())
    with pytest.raises(StorageError, match="connect:") as caught:
        await db.run(failing())
    assert PASSWORD not in text_of(caught.value)
    assert clock.sleeps == []  # not a lost connection: there is nothing to retry
    with pytest.raises(StorageError, match="connect:"):
        async with db.snapshot():
            pass  # pragma: no cover - never reached


async def test_connect_argument_of_the_wrong_type_is_a_storage_error() -> None:
    """``timeout=abc`` fails inside the driver's coroutine, which SQLAlchemy reports as a lost
    connection: still ``StorageError``, and with retries off nothing is retried."""
    clock = FakeClock()
    db = create_database(
        pointing(database_url=SecretStr(PORT_1 + "?timeout=abc")), clock, FakeRng()
    )
    with pytest.raises(StorageError):
        await db.run(failing())
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql+asyncpg://u:{PASSWORD}@127.0.0.1:notaport/none",  # ValueError
        f"not a url {PASSWORD}",  # SQLAlchemy cannot parse it
        f"nosuchdriver://u:{PASSWORD}@127.0.0.1:1/none",  # unknown dialect
    ],
)
def test_url_sqlalchemy_cannot_use_is_a_config_error(url: str) -> None:
    """A URL no engine can be built from is a bad setting, and its text is never repeated."""
    with pytest.raises(ConfigError, match="LEADATLAS_DATABASE_URL is not a usable") as caught:
        create_database(pointing(database_url=SecretStr(url)), FakeClock(), FakeRng())
    assert PASSWORD not in text_of(caught.value)


def test_upgrade_sql_needs_no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline mode: nothing is applied and no connection is made, with or without a URL."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        msg = "offline mode must not connect"
        raise AssertionError(msg)

    monkeypatch.setattr(socket.socket, "connect", refuse)
    head = head_revision()
    for sql in (upgrade_sql(), upgrade_sql(f"postgresql+asyncpg://u:{PASSWORD}@localhost/x")):
        assert sql.startswith("BEGIN;")
        assert "CREATE EXTENSION IF NOT EXISTS pg_trgm;" in sql
        assert "CREATE TABLE business (" in sql
        assert f"UPDATE alembic_version SET version_num='{head}'" in sql  # noqa: S608
        assert sql.rstrip().endswith("COMMIT;")
    assert PASSWORD not in upgrade_sql(f"postgresql+asyncpg://u:{PASSWORD}@localhost/x")
