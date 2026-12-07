"""Fixtures of the end-to-end tests: the network guard, the product and the test database.

``guard`` is what a test asks for (``usefixtures``) when it may start a search or a browser: it
skips, naming the missing tool, where the platform has no guard. ``e2e`` is the product (the
real command, the real worker) started from a temporary folder against the per-session database,
which is emptied before every scenario.
"""

import socket
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from tests.integration.db.fixtures import pg_url
from tests.integration.e2e import guard as guard_module
from tests.integration.e2e.database import TestDatabase
from tests.integration.e2e.guard import GuardFactory
from tests.integration.e2e.scenario import E2e

__all__ = ["e2e", "guard", "pg_url"]

LISTENER_TRIES = 8
LISTEN_BACKLOG = 8


def listen_on_free_port() -> tuple[socket.socket, socket.socket, int]:
    """A listening TCP socket and a bound UDP socket of the test process, on one free loopback
    port (so the guard's probe can try both protocols)."""
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    for _ in range(LISTENER_TRIES):
        udp.bind(("127.0.0.1", 0))
        port = udp.getsockname()[1]
        try:
            tcp.bind(("127.0.0.1", port))
        except OSError:
            continue
        tcp.listen(LISTEN_BACKLOG)
        return tcp, udp, port
    tcp.close()
    udp.close()
    raise pytest.fail(f"no free loopback port for both TCP and UDP in {LISTENER_TRIES} tries")


@pytest.fixture(scope="session")
def refused_port() -> Iterator[int]:
    """A loopback port the test process listens on (TCP and UDP) for the whole session.

    The guard's self-check tries it: a refused connection to a port that really listens proves
    the refusal better than one to a closed port, which nobody would answer anyway.
    """
    tcp, udp, port = listen_on_free_port()
    try:
        yield port
    finally:
        tcp.close()
        udp.close()


@pytest.fixture(scope="session")
def guards(
    tmp_path_factory: pytest.TempPathFactory, pg_url: str, refused_port: int
) -> GuardFactory | None:
    """The session's guard factory, its profile proven effective once; ``None`` without a tool."""
    reason = guard_module.missing_tool()
    if reason is not None:
        return None
    factory = guard_module.GuardFactory(tmp_path_factory.getbasetemp().resolve())
    port = TestDatabase(pg_url).port
    try:
        with guard_module.udp_echo() as echo:
            guard_module.self_check(
                factory.build(tcp=(port,), udp=(echo,)),
                allowed=port,
                refused=refused_port,
                echo=echo,
            )
    except guard_module.GuardIneffectiveError as exc:
        pytest.fail(
            f"no product process may start: the network guard is not effective ({exc})",
            pytrace=False,
        )
    return factory


@pytest.fixture
def guard(guards: GuardFactory | None) -> GuardFactory:
    """Required by a test that may start a search or a browser: without a guard it skips."""
    if guards is None:
        pytest.skip(
            "this scenario may start a search or a browser and cannot prove it stays offline: "
            f"{guard_module.missing_tool()}"
        )
    return guards


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """The scenario's folder, by its real path (the network guard matches real paths)."""
    return tmp_path.resolve()


@pytest.fixture
async def e2e(folder: Path, pg_url: str, guards: GuardFactory | None) -> AsyncIterator[E2e]:
    """The product against the empty per-session database, from a temporary folder."""
    db = TestDatabase(pg_url)
    await db.truncate()
    scenario = E2e(folder, pg_url, guards, db)
    try:
        yield scenario
    finally:
        await scenario.cleanup()
