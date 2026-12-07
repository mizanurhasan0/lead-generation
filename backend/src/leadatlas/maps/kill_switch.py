"""Kill switch of detail strategy P (02-maps.md section 6.4).

Counts consecutive **strategy failures** only (no record, identity mismatch, a non-JSON 200 that
is not a block page). Blocks are counted once, by the shared circuit breaker, never here. After
the cooldown exactly one probe uses P; a failed probe doubles the cooldown, capped at 960 s.
State is in memory and guarded by one ``asyncio.Lock``.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from leadatlas.domain import Clock
from leadatlas.maps.tuning import DETAIL_KILL_COOLDOWN_CAP_S


@dataclass(frozen=True, slots=True)
class Admission:
    """A call let through by a switch. Only the call holding ``probe=True`` owns the probe slot:
    only it may free the slot or turn its outcome into the probe's verdict."""

    probe: bool


class KillSwitch:
    """Closed, open until a time, or letting one probe through."""

    def __init__(self, clock: Clock, *, threshold: int, cooldown_s: float) -> None:
        self._clock = clock
        self._threshold = threshold
        self._base_cooldown_s = cooldown_s
        self._cooldown_s = cooldown_s
        self._lock = asyncio.Lock()
        self.failures = 0
        self._open_until: datetime | None = None
        self._probing = False

    @property
    def is_open(self) -> bool:
        """Whether P is currently switched off (a running probe counts as open)."""
        return self._open_until is not None

    async def allow(self) -> Admission | None:
        """``None`` when P is off; else this call's admission (after the cooldown exactly one
        call is admitted as the probe)."""
        async with self._lock:
            if self._open_until is None:
                return Admission(probe=False)
            if self._probing or self._clock.now() < self._open_until:
                return None
            self._probing = True
            return Admission(probe=True)

    async def success(self, admission: Admission) -> None:
        """A valid, matching answer. It closes an open switch only when it is the probe's."""
        async with self._lock:
            self.failures = 0
            if admission.probe or self._open_until is None:
                self._open_until = None
                self._probing = False
                self._cooldown_s = self._base_cooldown_s

    async def failure(self, admission: Admission) -> None:
        """A strategy failure; opens at the threshold, a failed probe re-opens with 2x cooldown.
        A late non-probe failure while the switch is already open changes nothing."""
        async with self._lock:
            if admission.probe:
                self._cooldown_s = min(self._cooldown_s * 2, DETAIL_KILL_COOLDOWN_CAP_S)
                self.failures += 1
                self._open()
            elif self._open_until is None:
                self.failures += 1
                if self.failures >= self._threshold:
                    self._open()

    async def release(self, admission: Admission) -> None:
        """A call that ended without a verdict on P (a block, a cancellation, any other
        exception) frees the probe slot, but only if it holds it."""
        if not admission.probe:
            return
        async with self._lock:
            self._probing = False

    def _open(self) -> None:
        self._open_until = self._clock.now() + timedelta(seconds=self._cooldown_s)
        self._probing = False
