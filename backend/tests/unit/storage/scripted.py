"""A scripted stand-in for a database connection, for unit tests of repository control flow.

Every statement is compiled with the PostgreSQL (asyncpg) dialect, so SQL construction errors
surface without a server, and recorded as text. A responder picks the result per statement.
The real behaviour against PostgreSQL is covered by ``tests/integration/db`` and the ``sql``
variant of ``tests/contract/repos``.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy.dialects.postgresql.asyncpg import dialect as asyncpg_dialect
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from leadatlas.storage.db import Database
from tests.fakes import FakeClock, FakeRng

DIALECT = asyncpg_dialect()  # type: ignore[no-untyped-call]  # untyped SQLAlchemy dialect


@dataclass
class Result:
    """What one statement returns: rows (mappings), and the affected row count."""

    rows: Sequence[Mapping[str, Any]] = ()
    rowcount: int = 1

    def mappings(self) -> "Result":
        return self

    def all(self) -> list[Mapping[str, Any]]:
        return list(self.rows)

    def first(self) -> Mapping[str, Any] | None:
        return self.rows[0] if self.rows else None

    def one(self) -> Mapping[str, Any]:
        assert len(self.rows) == 1
        return self.rows[0]

    def __iter__(self) -> Iterator[Mapping[str, Any]]:
        return iter(self.rows)

    def scalar(self) -> Any:
        row = self.first()
        return None if row is None else next(iter(row.values()))

    def scalar_one(self) -> Any:
        return next(iter(self.one().values()))

    def scalar_one_or_none(self) -> Any:
        return self.scalar()

    def scalars(self) -> list[Any]:
        return [next(iter(r.values())) for r in self.rows]

    async def partitions(self, size: int) -> AsyncIterator[list[Mapping[str, Any]]]:
        rows = list(self.rows)
        for start in range(0, len(rows), size):
            yield rows[start : start + size]

    async def close(self) -> None:
        return None


type Responder = Callable[[str, Mapping[str, Any]], Result | None]


@dataclass
class ScriptedConn:
    """Compiles and records statements; answers through ``responder`` (default: empty, 1 row)."""

    responder: Responder = field(default=lambda _sql, _params: None)
    executed: list[str] = field(default_factory=list)
    params: list[dict[str, Any]] = field(default_factory=list)

    def _record(self, stmt: Any, params: Any) -> Result:
        compiled = stmt.compile(dialect=DIALECT)
        sql = str(compiled)
        merged = dict(compiled.params)
        if isinstance(params, Mapping):
            merged.update(params)
        self.executed.append(sql)
        self.params.append(merged)
        return self.responder(sql, merged) or Result()

    async def execute(self, stmt: Any, params: Any = None) -> Result:
        return self._record(stmt, params)

    async def stream(self, stmt: Any) -> Result:
        return self._record(stmt, None)


class ScriptedDatabase(Database):
    """``Database`` whose transactions run on one ``ScriptedConn``."""

    def __init__(self, conn: ScriptedConn) -> None:
        super().__init__(cast(AsyncEngine, None), clock=FakeClock(), rng=FakeRng())
        self.conn = conn
        self.calls: list[dict[str, Any]] = []

    async def run[T](
        self,
        fn: Callable[[AsyncConnection], Awaitable[T]],
        *,
        isolation: Any = None,
        read_only: bool = False,
        idempotent: bool = True,
        retry_unique: bool = False,
    ) -> T:
        self.calls.append(
            {"read_only": read_only, "idempotent": idempotent, "retry_unique": retry_unique}
        )
        del isolation
        return await fn(cast(AsyncConnection, self.conn))

    @asynccontextmanager
    async def snapshot(self) -> AsyncIterator[AsyncConnection]:
        yield cast(AsyncConnection, self.conn)


def when(*pairs: tuple[str, Result]) -> Responder:
    """Responder answering the first pair whose text occurs in the SQL."""

    def respond(sql: str, params: Mapping[str, Any]) -> Result | None:
        del params
        for needle, result in pairs:
            if needle in sql:
                return result
        return None

    return respond
