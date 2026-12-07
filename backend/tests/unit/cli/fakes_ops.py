"""Scripted canary, schema tools, diagnostics and interrupts for CLI tests."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from leadatlas.cli.runtime import CheckLevel, CheckResult
from leadatlas.domain import CanaryMode, CanaryOutcome, CanaryRun
from tests.fakes import FakeClock


class FakeCanary:
    def __init__(self, clock: FakeClock, outcome: CanaryOutcome | None) -> None:
        self._clock = clock
        self.outcome = outcome
        self.modes: list[CanaryMode] = []

    async def run(self, mode: CanaryMode) -> CanaryRun | None:
        self.modes.append(mode)
        if self.outcome is None:
            return None
        return CanaryRun(
            id=uuid.UUID(int=7), mode=mode, started_at=self._clock.now(),
            finished_at=self._clock.now(), duration_ms=1200, outcome=self.outcome,
            reasons=("fill:rating",), places=18, next_due_at=self._clock.now(),
        )  # fmt: skip


class FakeSchema:
    def __init__(self, current: str | None, head: str = "0001") -> None:
        self.current = current
        self.head = head
        self.upgraded = 0

    async def current_revision(self) -> str | None:
        return self.current

    def head_revision(self) -> str | None:
        return self.head

    async def upgrade(self) -> None:
        self.upgraded += 1
        self.current = self.head

    def upgrade_sql(self) -> str:
        return "CREATE TABLE business (...);"


class FakeDiagnostics:
    def __init__(self, levels: dict[str, CheckLevel] | None = None) -> None:
        self.levels = levels or {}
        self.called: list[str] = []

    def _result(self, name: str) -> CheckResult:
        self.called.append(name)
        level = self.levels.get(name, CheckLevel.OK)
        hint = f"{name} hint" if level is not CheckLevel.OK else f"{name} fine"
        return CheckResult(name=name, level=level, hint=hint)

    async def database(self) -> CheckResult:
        return self._result("database")

    async def migrations(self) -> CheckResult:
        return self._result("migrations")

    async def chrome(self) -> CheckResult:
        return self._result("chrome")

    async def dns(self) -> CheckResult:
        return self._result("dns")


class ScriptedInterrupts:
    """Reports Ctrl-C after ``after`` checks of ``requested`` (``None`` = never)."""

    def __init__(self, after: int | None = None) -> None:
        self._after = after
        self._checks = 0

    @contextmanager
    def install(self) -> Iterator[None]:
        yield

    @property
    def requested(self) -> bool:
        self._checks += 1
        return self._after is not None and self._checks > self._after
