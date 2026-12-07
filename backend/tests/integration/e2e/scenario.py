"""One scenario's product: where it starts, where its clients are pointed, what it ran.

``E2e`` is built by the ``e2e`` fixture: the real command and the real worker, started from a
temporary folder against the per-session test database. Before the first start a scenario points
the product's clients at its fake servers (``point``), opens their ports to the network guard
(``open_ports``) and may add settings (``settings``).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from tests.integration.e2e.database import TestDatabase, port_of
from tests.integration.e2e.env import Origins, environment
from tests.integration.e2e.guard import GuardFactory, NetworkGuard
from tests.integration.e2e.runner import (
    DEFAULT_TIMEOUT_S,
    Completed,
    Process,
    Processes,
    Product,
)


@dataclass(slots=True)
class E2e:
    """The product of one scenario, and every process it started."""

    tmp: Path
    database_url: str
    guards: GuardFactory | None
    db: TestDatabase
    origins: Origins = field(default_factory=Origins)
    settings: dict[str, str] = field(default_factory=dict)
    tcp: tuple[int, ...] = ()
    udp: tuple[int, ...] = ()
    _runs: list[Processes] = field(default_factory=list)

    @property
    def guard(self) -> NetworkGuard | None:
        """The guard of this scenario: the database port and the opened ports, nothing else."""
        if self.guards is None:
            return None
        return self.guards.build(tcp=(port_of(self.database_url), *self.tcp), udp=self.udp)

    @property
    def product(self) -> Product:
        """The product as started now: its environment is read at every start."""
        env = environment(self.database_url, self.tmp, self.origins, extra=self.settings)
        return Product(env, self.tmp, self.guard)

    def point(self, **origins: str) -> None:
        """Point the product's clients at fake servers (by origin name, see ``Origins``)."""
        self.origins = Origins(**origins)

    def open_ports(self, *, tcp: Sequence[int] = (), udp: Sequence[int] = ()) -> None:
        """Let the product also reach these loopback ports: the scenario's fake servers."""
        self.tcp, self.udp = tuple(tcp), tuple(udp)

    async def start(self, argv: Sequence[str]) -> Process:
        """Start one guarded process and remember it, so nothing outlives the scenario."""
        processes = Processes(self.product)
        self._runs.append(processes)
        return await processes.start(argv)

    async def run(self, *args: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> Completed:
        """Run ``leadatlas <args>`` to the end."""
        process = await self.start(self.product.command(*args))
        return await process.wait(timeout_s)

    async def worker(self) -> Process:
        """Start the real worker process (``python -m leadatlas.jobs.worker``)."""
        return await self.start(self.product.worker())

    async def cleanup(self) -> None:
        """Stop what a failing scenario left running, then close the test's database engine."""
        for processes in self._runs:
            await processes.cleanup()
        await self.db.dispose()
