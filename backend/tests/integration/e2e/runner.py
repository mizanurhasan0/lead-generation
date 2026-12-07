"""Starting the real ``leadatlas`` command and the real worker as subprocesses.

The command is the console script of the test's own virtual environment, run in a temporary
folder with the environment of ``env.py`` and, where the platform has one, under the network
guard. Output is collected while the process runs, so a timeout or a kill can still report
everything that was printed.
"""

import asyncio
import signal
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from tests.integration.e2e.guard import NetworkGuard

LEADATLAS = Path(sys.executable).with_name("leadatlas")
"""``bin/leadatlas`` next to the interpreter that runs the tests (no ``uv`` inside a test)."""
WORKER_ARGS = ("-m", "leadatlas.jobs.worker")
"""The worker is started as ``python -m leadatlas.jobs.worker`` (jobs/worker.py)."""
DEFAULT_TIMEOUT_S = 120.0
DRAIN_TIMEOUT_S = 5.0
CHUNKS = 65536


class CommandTimeoutError(AssertionError):
    """A command did not finish within its explicit timeout; the message carries its output."""


@dataclass(frozen=True, slots=True)
class Completed:
    """A finished command: what was run, its exit code and both output streams."""

    argv: tuple[str, ...]
    code: int
    out: str
    err: str

    @property
    def text(self) -> str:
        """Both streams, as one text."""
        return self.out + self.err


@dataclass(frozen=True, slots=True)
class Product:
    """How the product is started: environment, working folder and network guard."""

    env: dict[str, str]
    cwd: Path
    guard: NetworkGuard | None

    def command(self, *args: str) -> tuple[str, ...]:
        """The guarded command line of ``leadatlas <args>``."""
        return self._wrap((str(LEADATLAS), *args))

    def worker(self) -> tuple[str, ...]:
        """The guarded command line of the worker process."""
        return self._wrap((sys.executable, *WORKER_ARGS))

    def _wrap(self, argv: tuple[str, ...]) -> tuple[str, ...]:
        return argv if self.guard is None else self.guard.wrap(argv)


class Process:
    """A running product process; its output grows in ``out`` and ``err`` until it exits."""

    def __init__(self, argv: tuple[str, ...], proc: asyncio.subprocess.Process) -> None:
        self.argv = argv
        self._proc = proc
        self._out: list[bytes] = []
        self._err: list[bytes] = []
        self._readers = [
            asyncio.ensure_future(self._pump(proc.stdout, self._out)),
            asyncio.ensure_future(self._pump(proc.stderr, self._err)),
        ]

    @property
    def out(self) -> str:
        """Standard output so far."""
        return b"".join(self._out).decode("utf-8", errors="replace")

    @property
    def err(self) -> str:
        """Standard error so far."""
        return b"".join(self._err).decode("utf-8", errors="replace")

    @property
    def text(self) -> str:
        """Both streams so far, as one text."""
        return self.out + self.err

    @property
    def running(self) -> bool:
        """Whether the process has not exited yet."""
        return self._proc.returncode is None

    async def wait(self, timeout_s: float) -> Completed:
        """Wait for the exit; after ``timeout_s`` kill the process and fail with its output."""
        try:
            async with asyncio.timeout(timeout_s):
                code = await self._proc.wait()
                await self.drain()
        except TimeoutError:
            await self.stop()
            raise CommandTimeoutError(self.describe(f"did not exit within {timeout_s} s")) from None
        return Completed(self.argv, code, self.out, self.err)

    async def drain(self) -> None:
        """Collect the rest of both output streams (a child may hold them open a moment)."""
        try:
            await asyncio.wait_for(asyncio.gather(*self._readers), DRAIN_TIMEOUT_S)
        except TimeoutError:
            for reader in self._readers:
                reader.cancel()
            await asyncio.gather(*self._readers, return_exceptions=True)

    async def stop(self) -> None:
        """Kill the process with a real ``SIGKILL`` and collect what is left of its output."""
        if self.running:
            self._proc.send_signal(signal.SIGKILL)
        await self.drain()
        await self._proc.wait()

    async def terminate(self, timeout_s: float) -> Completed:
        """Ask the process to stop (``SIGTERM``), then wait for its exit as ``wait`` does."""
        if self.running:
            self._proc.send_signal(signal.SIGTERM)
        return await self.wait(timeout_s)

    def describe(self, problem: str) -> str:
        """A failure message: the problem, the command line and both output streams."""
        return (
            f"{problem}\ncommand: {' '.join(self.argv)}\n"
            f"--- stdout ---\n{self.out}\n--- stderr ---\n{self.err}"
        )

    @staticmethod
    async def _pump(stream: asyncio.StreamReader | None, into: list[bytes]) -> None:
        if stream is None:
            return
        while chunk := await stream.read(CHUNKS):
            into.append(chunk)


class Processes:
    """Every process started for one test; the fixture stops whatever a test leaves running."""

    def __init__(self, product: Product) -> None:
        self._product = product
        self._started: list[Process] = []

    async def start(self, argv: Sequence[str]) -> Process:
        """Start one guarded process in the product's folder and environment."""
        command = tuple(argv)
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=self._product.cwd,
            env=self._product.env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        process = Process(command, proc)
        self._started.append(process)
        return process

    def command(self, *args: str) -> Sequence[str]:
        """The command line of ``leadatlas <args>``."""
        return self._product.command(*args)

    async def run(self, *args: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> Completed:
        """Run ``leadatlas <args>`` to the end; fail with its output when it does not."""
        process = await self.start(self.command(*args))
        return await process.wait(timeout_s)

    async def cleanup(self) -> None:
        """Stop every process that is still running (a test that failed before its own cleanup)."""
        for process in self._still_running():
            await process.stop()

    def _still_running(self) -> Iterable[Process]:
        return (process for process in self._started if process.running)
