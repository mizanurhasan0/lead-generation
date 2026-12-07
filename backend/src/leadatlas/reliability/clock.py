"""Real time and randomness: ``SystemClock`` and ``SystemRng``.

This is the only file in ``jobs`` and ``reliability`` that may touch ``datetime.now``,
``asyncio.sleep``, ``random`` or ``uuid.uuid4`` (06-jobs-reliability.md, hard rules).
Everything else receives a ``Clock``, an ``Rng`` and an ``IdFactory`` by injection so tests can
replace them.
"""

import asyncio
import random
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

type IdFactory = Callable[[], uuid.UUID]
"""Source of new row ids; injected so tests get deterministic ids."""


def new_uuid() -> uuid.UUID:
    """Return a random (version 4) UUID; the production ``IdFactory``."""
    return uuid.uuid4()


class SystemClock:
    """The wall clock in UTC and a real ``asyncio`` sleep."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC time."""
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        """Wait ``seconds`` (a negative value waits zero seconds)."""
        await asyncio.sleep(max(seconds, 0.0))


class SystemRng:
    """Pseudo-randomness for jitter and scheduling; not suitable for secrets."""

    def __init__(self, seed: int | None = None) -> None:
        # Jitter and schedule spreading only; nothing security-relevant is drawn here.
        self._random = random.Random(seed)  # noqa: S311

    def uniform(self, a: float, b: float) -> float:
        """Return a float drawn uniformly from ``a..b``."""
        return self._random.uniform(a, b)

    def gauss(self, mu: float, sigma: float) -> float:
        """Return a float drawn from a normal distribution."""
        return self._random.gauss(mu, sigma)

    def shuffle[T](self, items: Sequence[T]) -> tuple[T, ...]:
        """Return the items in a random order; the input is not modified."""
        shuffled = list(items)
        self._random.shuffle(shuffled)
        return tuple(shuffled)
