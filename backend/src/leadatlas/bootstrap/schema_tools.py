"""``open_schema_tools``: Alembic for ``leadatlas db migrate`` (05 §11), no schema check.

``head_revision`` and ``upgrade_sql`` are offline: they need no database, not even a configured
one. The other two open an engine on first use and never check that the schema is current:
moving it to head is their job. A database that cannot be reached is ``StorageError`` (the
CLI's exit 69), never a raw driver error; without ``database_url`` they are ``ConfigError``.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from leadatlas.domain import Settings, StorageError
from leadatlas.reliability import SystemClock, SystemRng
from leadatlas.storage import (
    Database,
    create_database,
    current_revision,
    head_revision,
    run_migrations,
    upgrade_sql,
)


class AlembicSchemaTools:
    """``SchemaTools`` of ``cli.runtime``: the four operations behind ``leadatlas db migrate``."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._db: Database | None = None

    def head_revision(self) -> str | None:
        """The head revision of the migration scripts (no database needed)."""
        return head_revision()

    def upgrade_sql(self) -> str:
        """The SQL that takes an empty database to head (offline mode; nothing is applied)."""
        return upgrade_sql(self._url())

    async def current_revision(self) -> str | None:
        """The revision stored in the database; ``None`` for an empty one."""
        return await _connected(self._engine(), current_revision)

    async def upgrade(self) -> None:
        """Apply every migration up to head."""
        await _connected(self._engine(), run_migrations)

    async def aclose(self) -> None:
        """Dispose the engine, if an online operation ever built one."""
        if self._db is not None:
            await self._db.dispose()

    def _engine(self) -> AsyncEngine:
        """The engine for an online operation; ``ConfigError`` when no database is configured."""
        if self._db is None:
            self._db = create_database(self._settings, SystemClock(), SystemRng())
        return self._db.engine

    def _url(self) -> str | None:
        """The configured URL for the dialect, or ``None`` to assume the application's own."""
        configured = self._settings.database_url
        return configured.get_secret_value() if configured is not None else None


async def _connected[T](engine: AsyncEngine, step: Callable[[AsyncEngine], Awaitable[T]]) -> T:
    """Run one migration step; a database that cannot be reached is ``StorageError``."""
    try:
        return await step(engine)
    except (SQLAlchemyError, OSError) as exc:
        msg = "the database cannot be reached"
        raise StorageError(msg) from exc


@asynccontextmanager
async def open_schema_tools(settings: Settings) -> AsyncIterator[AlembicSchemaTools]:
    """Alembic access for ``settings``; a database is only touched by an online operation."""
    tools = AlembicSchemaTools(settings)
    try:
        yield tools
    finally:
        await tools.aclose()
