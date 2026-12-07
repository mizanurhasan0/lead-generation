"""``EmptyGuard``: tells a genuinely empty cell from a block that looks like emptiness (02 §8.4).

Every ``maps_empty_streak_limit`` consecutive clean empties one control search re-issues page 0
of the last good query. If it comes back much thinner than before, the empties were a block.
Once a control failed the anomaly is latched (decision (d), decisions-phase1 W2-4): every later
empty cell runs a control search and stays an ``EMPTY_ANOMALY`` block until one passes. One
guard per collector instance; its state is guarded by one ``asyncio.Lock``.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from leadatlas.domain import BlockKind, BlockSignal, CellQuery, Clock
from leadatlas.maps.browser import BudgetSpentError
from leadatlas.maps.signals import make_signal
from leadatlas.maps.tuning import EMPTY_GUARD_GOOD_MIN

type ControlOutcome = tuple[int, BlockSignal | None]
"""Records on the control's page 0, and its block if it had one."""
type ControlSearch = Callable[[CellQuery], Awaitable[ControlOutcome]]

EMPTY_CELL = "empty_cell"
UNVERIFIED = "empty_streak_unverified"
CONTROL_PASSED = "empty_control_passed"


@dataclass(frozen=True, slots=True)
class EmptyJudgement:
    """``block`` set means the empty page is treated as a refusal; ``warnings`` otherwise."""

    block: BlockSignal | None
    warnings: tuple[str, ...]


class EmptyGuard:
    """Streak counter plus control search; see the module docstring."""

    def __init__(self, *, limit: int, clock: Clock, target: str) -> None:
        self._limit = limit
        self._clock = clock
        self._target = target
        self._lock = asyncio.Lock()
        self._streak = 0
        self._last_good: tuple[CellQuery, int] | None = None
        self._latched = False
        """A control search failed: empties cannot be trusted until one passes again."""

    async def record_page0(self, query: CellQuery, records: int) -> None:
        """Note a page 0 with ``records >= 1`` records; a rich one becomes the control query."""
        async with self._lock:
            self._streak = 0
            if records >= EMPTY_GUARD_GOOD_MIN:
                self._last_good = (query, records)

    async def judge_empty(self, control: ControlSearch) -> EmptyJudgement:
        """Judge one clean empty page 0; may run ``control`` once (it acquires the limiter)."""
        async with self._lock:
            self._streak += 1
            if not self._latched and self._streak % self._limit != 0:
                return EmptyJudgement(None, (EMPTY_CELL,))
            if self._last_good is None:
                return EmptyJudgement(None, (EMPTY_CELL, UNVERIFIED))
            query, good_count = self._last_good
            # The lock is deliberately held over this network call. It runs at most once per
            # ``limit`` empties (every empty only while latched), and the empties queued behind
            # it must be judged by its verdict, not accepted or probed in parallel with it.
            try:
                records, block = await control(query)
            except BudgetSpentError:
                self._streak -= 1  # no verdict: the next empty cell runs the control again
                if not self._latched:
                    raise
                # Latched (decision (d)): only a passing control may accept an empty cell.
                return self._anomaly("control_unfinished")
            if block is not None:
                return EmptyJudgement(block, ())
            if records >= max(1, good_count // 2):
                self._streak = 0
                self._latched = False
                return EmptyJudgement(None, (EMPTY_CELL, CONTROL_PASSED))
            # Only a control that passes unlatches: an empty page alone proves nothing now.
            self._latched = True
            return self._anomaly("control_failed")

    def _anomaly(self, detail: str) -> EmptyJudgement:
        return EmptyJudgement(
            make_signal(BlockKind.EMPTY_ANOMALY, self._target, detail, self._clock), ()
        )
