"""Deterministic time and randomness: ``FakeClock`` and ``FakeRng``."""

import asyncio
import random
from collections import deque
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

DEFAULT_START = datetime(2026, 1, 1, tzinfo=UTC)


class FakeClock:
    """A manually advanced clock; ``sleep`` advances time instantly and records the wait."""

    def __init__(self, start: datetime = DEFAULT_START) -> None:
        if start.tzinfo is None:
            msg = "FakeClock needs a timezone-aware start time"
            raise ValueError(msg)
        self._now = start.astimezone(UTC)
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        """Return the current fake time (UTC)."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move time forward by ``seconds``; moving backwards is an error."""
        if seconds < 0:
            msg = f"cannot move the clock backwards ({seconds} s)"
            raise ValueError(msg)
        self._now += timedelta(seconds=seconds)

    async def sleep(self, seconds: float) -> None:
        """Record the wait, advance time by it (negative counts as 0) and yield to the loop."""
        self.sleeps.append(seconds)
        self.advance(max(seconds, 0.0))
        await asyncio.sleep(0)


class FakeRng:
    """Randomness that is either seeded (``FakeRng(seed)``) or scripted (``FakeRng.scripted``).

    In scripted mode ``uniform`` and ``gauss`` return the scripted values in order and raise
    ``LookupError`` when the script runs out; ``shuffle`` applies scripted index permutations
    and keeps the original order when none is left.
    """

    def __init__(self, seed: int = 0) -> None:
        # Test double only: reproducible pseudo-randomness is the point, not secrecy.
        self._random: random.Random | None = random.Random(seed)  # noqa: S311
        self._uniform: deque[float] = deque()
        self._gauss: deque[float] = deque()
        self._permutations: deque[tuple[int, ...]] = deque()
        self.calls: list[tuple[str, tuple[float, ...]]] = []

    @classmethod
    def scripted(
        cls,
        *,
        uniform: Iterable[float] = (),
        gauss: Iterable[float] = (),
        permutations: Iterable[Sequence[int]] = (),
    ) -> "FakeRng":
        """Build a scripted generator returning exactly the given values."""
        rng = cls()
        rng._random = None
        rng._uniform.extend(uniform)
        rng._gauss.extend(gauss)
        rng._permutations.extend(tuple(p) for p in permutations)
        return rng

    def uniform(self, a: float, b: float) -> float:
        """Return a value between ``a`` and ``b``."""
        self.calls.append(("uniform", (a, b)))
        if self._random is not None:
            return self._random.uniform(a, b)
        value = _pop(self._uniform, "uniform")
        if not min(a, b) <= value <= max(a, b):
            msg = f"scripted uniform value {value} is outside {a}..{b}"
            raise ValueError(msg)
        return value

    def gauss(self, mu: float, sigma: float) -> float:
        """Return a normally distributed value (scripted values are returned as given)."""
        self.calls.append(("gauss", (mu, sigma)))
        if self._random is not None:
            return self._random.gauss(mu, sigma)
        return _pop(self._gauss, "gauss")

    def shuffle[T](self, items: Sequence[T]) -> tuple[T, ...]:
        """Return the items reordered; ``items`` itself is not modified."""
        self.calls.append(("shuffle", (float(len(items)),)))
        if self._random is not None:
            shuffled = list(items)
            self._random.shuffle(shuffled)
            return tuple(shuffled)
        if not self._permutations:
            return tuple(items)
        order = self._permutations.popleft()
        if sorted(order) != list(range(len(items))):
            msg = f"scripted permutation {order} does not fit {len(items)} items"
            raise ValueError(msg)
        return tuple(items[i] for i in order)


def _pop(script: deque[float], name: str) -> float:
    if not script:
        msg = f"FakeRng: the scripted {name} values are exhausted"
        raise LookupError(msg)
    return script.popleft()
