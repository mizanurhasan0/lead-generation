"""Engine, unit of work, retries and error translation (05-storage.md section 10).

Every public repository method is exactly one ``Database.run`` call, so one method is one
transaction. No SQLAlchemy or asyncpg exception leaves this module: after the retries, or for
any other database error, ``StorageError`` is raised with the original as ``__cause__``.
A URL no engine can be built from is ``ConfigError``: a bad setting, and SQLAlchemy's own error
may quote the URL, password included.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, InterfaceError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from leadatlas.domain.errors import ConfigError, NotFound, StorageError
from leadatlas.domain.ports import Clock, Rng
from leadatlas.domain.settings import Settings

log = structlog.get_logger(__name__)

RETRY_WAITS_S = (0.05, 0.2, 0.8)  # 05 section 10; each multiplied by rng.uniform(0.5, 1.5)
JITTER = (0.5, 1.5)
POOL_RECYCLE_S = 1800
IDLE_IN_TRANSACTION_MS = 60_000
ALWAYS_RETRIED = frozenset({"40001", "40P01", "55P03"})
UNIQUE_VIOLATION = "23505"
FK_VIOLATION = "23503"
STATEMENT_TIMEOUT = "57014"
ADMIN_SHUTDOWN = "57P01"
DRIVER_ERRORS = (SQLAlchemyError, OSError)  # asyncpg errors arrive wrapped by SQLAlchemy
UNUSABLE_URL_ERRORS: tuple[type[BaseException], ...] = (TypeError, ValueError, OverflowError)
"""What a URL the driver cannot use surfaces as when a connection is attempted: a connect
argument it does not know or cannot add up, or a port out of range."""

type Isolation = Literal["READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"]


class QueryTimeoutError(StorageError):
    """A statement hit ``statement_timeout`` (SQLSTATE 57014); never retried."""


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE behind a driver exception, if it has one."""
    for candidate in (getattr(exc, "orig", None), exc):
        code = getattr(candidate, "sqlstate", None)
        if isinstance(code, str):
            return code
    return None


def is_connection_error(exc: BaseException) -> bool:
    """Whether ``exc`` means the connection was lost (SQLSTATE class 08, 57P01, socket)."""
    code = sqlstate(exc)
    if code is not None:
        return code.startswith("08") or code == ADMIN_SHUTDOWN
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return True
    return isinstance(exc, OSError | InterfaceError)


def is_retryable(exc: BaseException, *, idempotent: bool, retry_unique: bool) -> bool:
    """Retry table of 05 section 10."""
    code = sqlstate(exc)
    if code in ALWAYS_RETRIED:
        return True
    if code == UNIQUE_VIOLATION:
        return retry_unique
    return idempotent and is_connection_error(exc)


def translate(exc: BaseException) -> Exception:
    """The domain exception for a driver error; the message never carries row values."""
    code = sqlstate(exc)
    if code == FK_VIOLATION:
        return NotFound("a referenced row does not exist")
    if code == STATEMENT_TIMEOUT:
        return QueryTimeoutError("statement timeout")
    return StorageError(f"database error (sqlstate {code or 'n/a'})")


@asynccontextmanager
async def connected(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One pooled connection for the block, closed on every exit; the only place one is opened.

    Only the attempt to connect is translated. A URL the driver cannot use surfaces there as a
    plain ``TypeError``, ``ValueError`` or ``OverflowError`` and becomes ``StorageError``, which
    nothing retries. Driver and connection errors pass on unchanged (``Database.run`` decides
    from them whether to retry), and so does whatever the block itself raises.
    """
    try:
        connection = await engine.connect()
    except UNUSABLE_URL_ERRORS as exc:
        msg = f"database error (connect: {type(exc).__name__})"
        raise StorageError(msg) from exc
    try:
        yield connection
    finally:
        await connection.close()


class Database:
    """One async engine per process and the ``run`` unit of work."""

    def __init__(
        self, engine: AsyncEngine, *, clock: Clock, rng: Rng, retry_attempts: int = 3
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._rng = rng
        self._retry_attempts = retry_attempts

    @property
    def engine(self) -> AsyncEngine:
        """The underlying engine (for migrations and tests)."""
        return self._engine

    async def run[T](
        self,
        fn: Callable[[AsyncConnection], Awaitable[T]],
        *,
        isolation: Isolation | None = None,
        read_only: bool = False,
        idempotent: bool = True,
        retry_unique: bool = False,
    ) -> T:
        """Run ``fn`` in one new transaction; commit on success, roll back on any exception.

        Serialization failures, deadlocks and lock timeouts are retried; unique violations only
        with ``retry_unique``; lost connections only when ``idempotent``.
        """
        attempt = 0
        while True:
            try:
                return await self._once(fn, isolation, read_only)
            except DRIVER_ERRORS as exc:
                retry = is_retryable(exc, idempotent=idempotent, retry_unique=retry_unique)
                if not retry or attempt >= self._retry_attempts:
                    raise translate(exc) from exc
                wait = RETRY_WAITS_S[min(attempt, len(RETRY_WAITS_S) - 1)]
                log.warning("storage.retry", sqlstate=sqlstate(exc), attempt=attempt + 1)
                await self._clock.sleep(wait * self._rng.uniform(*JITTER))
                attempt += 1

    async def _once[T](
        self,
        fn: Callable[[AsyncConnection], Awaitable[T]],
        isolation: Isolation | None,
        read_only: bool,
    ) -> T:
        async with connected(self._engine) as conn:
            if isolation is not None or read_only:
                await conn.execution_options(
                    isolation_level=isolation or "READ COMMITTED", postgresql_readonly=read_only
                )
            async with conn.begin():
                return await fn(conn)

    @asynccontextmanager
    async def snapshot(self) -> AsyncIterator[AsyncConnection]:
        """A ``REPEATABLE READ, READ ONLY`` transaction for streaming reads (no retries).

        ``idle_in_transaction_session_timeout`` is lifted so a slow consumer is not killed.
        """
        try:
            async with connected(self._engine) as conn:
                await conn.execution_options(
                    isolation_level="REPEATABLE READ", postgresql_readonly=True
                )
                async with conn.begin():
                    await conn.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
                    yield conn
        except DRIVER_ERRORS as exc:
            raise translate(exc) from exc

    async def dispose(self) -> None:
        """Close every pooled connection."""
        await self._engine.dispose()


def async_url(url: str) -> str:
    """Force the asyncpg driver on a ``postgresql://`` URL."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


def make_engine(url: str, settings: Settings) -> AsyncEngine:
    """Engine with the pool and session settings of 05 section 10.

    ``db_connect_timeout_s`` bounds every connection attempt, so a host that never answers ends
    in ``StorageError`` instead of the driver's own minute. A URL no engine can be built from
    raises ``ConfigError``; SQLAlchemy's error is dropped rather than chained or logged.
    """
    server_settings = {
        "application_name": "leadatlas",
        "timezone": "UTC",
        "statement_timeout": str(settings.db_statement_timeout_ms),
        "lock_timeout": str(settings.db_lock_timeout_ms),
        "idle_in_transaction_session_timeout": str(IDLE_IN_TRANSACTION_MS),
    }
    try:
        return create_async_engine(
            async_url(url),
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
            pool_recycle=POOL_RECYCLE_S,
            connect_args={
                "timeout": settings.db_connect_timeout_s,
                "server_settings": server_settings,
            },
        )
    except (SQLAlchemyError, TypeError, ValueError, OverflowError):
        msg = "LEADATLAS_DATABASE_URL is not a usable database URL"
        raise ConfigError(msg) from None


def create_database(settings: Settings, clock: Clock, rng: Rng) -> Database:
    """The process-wide ``Database`` for ``settings.database_url``."""
    url = settings.require_database_url().get_secret_value()
    return Database(
        make_engine(url, settings), clock=clock, rng=rng, retry_attempts=settings.db_retry_attempts
    )
