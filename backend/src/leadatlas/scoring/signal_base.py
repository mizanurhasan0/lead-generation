"""Building blocks of the signal catalogue: value type, kinds and permille constants."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from leadatlas.scoring.facts import LeadFacts

FULL = 1000
HALF = 500


class SignalKind(StrEnum):
    """Positive signals add points; penalties subtract them."""

    POSITIVE = "positive"
    PENALTY = "penalty"


@dataclass(frozen=True, slots=True)
class SignalValue:
    """A signal's value in permille and its reason."""

    permille: int
    reason: str


@dataclass(frozen=True, slots=True)
class Signal:
    """One entry of the catalogue."""

    name: str
    kind: SignalKind
    compute: Callable[[LeadFacts], SignalValue]
