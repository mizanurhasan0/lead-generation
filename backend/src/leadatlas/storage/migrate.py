"""Running Alembic from code, without ``alembic.ini`` (05-storage.md 11).

The application never migrates on start; ``check_schema_current`` raises
``SchemaNotCurrentError`` when the database is not at the head revision.
"""

import io
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from leadatlas.domain.errors import SchemaNotCurrentError
from leadatlas.storage.db import connected

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
OFFLINE_URL: Final = "postgresql+asyncpg://"
"""Names the dialect and nothing else: offline SQL needs one, but no server."""


def alembic_config(url: str | None = None) -> Config:
    """An Alembic ``Config`` pointing at ``storage/migrations``."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    if url is not None:
        cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def head_revision() -> str | None:
    """The single head revision of the migration scripts."""
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def upgrade_sql(url: str | None = None) -> str:
    """The SQL that takes an empty database to ``head``, rendered in Alembic's offline mode.

    Nothing is applied and no connection is opened. ``url`` only names the dialect; without one
    the application's own dialect is assumed, so ``leadatlas db migrate --sql`` also works with
    no database configured.
    """
    sql, notes = io.StringIO(), io.StringIO()
    cfg = Config(output_buffer=sql, stdout=notes)
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url or OFFLINE_URL)
    command.upgrade(cfg, "head", sql=True)
    return sql.getvalue()


def _with_connection(connection: Connection, action: str, revision: str) -> None:
    cfg = alembic_config()
    cfg.attributes["connection"] = connection
    if action == "upgrade":
        command.upgrade(cfg, revision)
    else:
        command.downgrade(cfg, revision)


async def run_migrations(engine: AsyncEngine, revision: str = "head") -> None:
    """``alembic upgrade <revision>`` on ``engine``'s database."""
    async with connected(engine) as conn, conn.begin():
        await conn.run_sync(_with_connection, "upgrade", revision)


async def downgrade(engine: AsyncEngine, revision: str = "base") -> None:
    """``alembic downgrade <revision>`` on ``engine``'s database."""
    async with connected(engine) as conn, conn.begin():
        await conn.run_sync(_with_connection, "downgrade", revision)


def _current(connection: Connection) -> str | None:
    return MigrationContext.configure(connection).get_current_revision()


async def current_revision(engine: AsyncEngine) -> str | None:
    """The revision stored in the database, or ``None`` for an empty one."""
    async with connected(engine) as conn:
        return await conn.run_sync(_current)


async def check_schema_current(engine: AsyncEngine) -> None:
    """Raise ``SchemaNotCurrentError`` unless the database is at the head revision."""
    current = await current_revision(engine)
    head = head_revision()
    if current != head:
        msg = f"database schema is at {current}, expected {head}; run `leadatlas db migrate`"
        raise SchemaNotCurrentError(msg)
