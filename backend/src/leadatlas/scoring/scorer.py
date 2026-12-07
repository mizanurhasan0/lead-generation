"""``WeightedScorer``: integer, explainable lead scores (03-coverage-scoring.md B1).

Pure: reads only the ``LeadView`` argument; no network, clock, randomness or settings.
"""

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from leadatlas.domain import InvalidInput, LeadScore, LeadView, ScorePart, ScoreProfile
from leadatlas.scoring.facts import LeadFacts
from leadatlas.scoring.profiles import (
    BUILTIN_PROFILES,
    MAX_CUSTOM_PROFILES,
    POSITIVE_SUM,
    profile_violations,
    weight_violations,
)
from leadatlas.scoring.signal_base import SignalKind
from leadatlas.scoring.signals import CATALOGUE

PERMILLE = 1000
HALF_PERMILLE = 500
FLOOR_PART = "floor"
FLOOR_REASON = "Score cannot go below 0"

# One weighted signal of a profile: catalogue entry index and weight (zero weights dropped).
type _Plan = tuple[tuple[int, int], ...]


def points_for(weight: int, permille: int) -> int:
    """Return ``weight * permille / 1000`` rounded half away from zero, in integers."""
    if weight >= 0:
        return (weight * permille + HALF_PERMILLE) // PERMILLE
    return -((-weight * permille + HALF_PERMILLE) // PERMILLE)


def _plan(profile: ScoreProfile) -> _Plan:
    return tuple(
        (i, profile.weights[s.name])
        for i, s in enumerate(CATALOGUE)
        if profile.weights.get(s.name, 0) != 0
    )


class WeightedScorer:
    """Implements ``domain.ports.Scorer`` with weighted permille signals.

    Every profile's positive weights sum to 100, so totals are 0..100 and the parts always sum
    to the total (a ``floor`` part absorbs a negative raw score).
    """

    def __init__(self, profiles: Mapping[str, ScoreProfile] = BUILTIN_PROFILES) -> None:
        problems = [
            f"{name}: {problem}"
            for name, profile in profiles.items()
            for problem in (
                weight_violations(profile)
                + ([] if profile.name == name else [f"stored under the name {name!r}"])
            )
        ]
        if problems:
            raise InvalidInput("Invalid score profiles: " + "; ".join(problems))
        self._base: Mapping[str, ScoreProfile] = MappingProxyType(dict(profiles))
        self._profiles: Mapping[str, ScoreProfile] = self._base
        self._plans: Mapping[str, _Plan] = MappingProxyType(
            {name: _plan(p) for name, p in profiles.items()}
        )

    def _extended(self, custom: Sequence[ScoreProfile]) -> "WeightedScorer":
        scorer = WeightedScorer.__new__(WeightedScorer)
        scorer._base = self._base
        scorer._profiles = MappingProxyType({**self._base, **{p.name: p for p in custom}})
        scorer._plans = MappingProxyType({n: _plan(p) for n, p in scorer._profiles.items()})
        return scorer

    def with_custom(self, profiles: Sequence[ScoreProfile]) -> "WeightedScorer":
        """Return a new scorer with this scorer's base profiles plus ``profiles``; custom
        profiles loaded earlier are replaced, not kept.

        Each custom profile is validated (``validate_profile`` rules, no clash with a base name,
        no duplicates, at most 20); all problems are reported together as ``InvalidInput``.
        This scorer is not changed.
        """
        problems: list[str] = []
        if len(profiles) > MAX_CUSTOM_PROFILES:
            problems.append(f"at most {MAX_CUSTOM_PROFILES} custom profiles, got {len(profiles)}")
        seen: set[str] = set()
        for profile in profiles:
            own = profile_violations(profile)
            if profile.name in self._base and profile.name not in BUILTIN_PROFILES:
                # built-in names are already reported by profile_violations
                own.append(f"name {profile.name!r} is already a base profile")
            if profile.name in seen:
                own.append(f"name {profile.name!r} is given twice")
            seen.add(profile.name)
            problems.extend(f"{profile.name}: {p}" for p in own)
        if problems:
            raise InvalidInput("Invalid custom score profiles: " + "; ".join(problems))
        return self._extended(profiles)

    def profile_names(self) -> tuple[str, ...]:
        """Return the names of every known profile, base profiles first."""
        return tuple(self._profiles)

    def score(self, lead: LeadView, profile: str) -> LeadScore:
        """Score ``lead`` under ``profile``; an unknown profile raises ``InvalidInput``."""
        plan = self._plans.get(profile)
        if plan is None:
            known = ", ".join(self._profiles)
            msg = f"Unknown score profile {profile!r}; known profiles: {known}"
            raise InvalidInput(msg)
        facts = LeadFacts.of(lead)
        parts: list[ScorePart] = []
        raw = 0
        for index, weight in plan:
            signal = CATALOGUE[index]
            value = signal.compute(facts)
            points = points_for(weight, value.permille)
            if signal.kind is SignalKind.POSITIVE or points < 0:
                parts.append(ScorePart(name=signal.name, points=points, reason=value.reason))
                raw += points
        if raw < 0:
            parts.append(ScorePart(name=FLOOR_PART, points=-raw, reason=FLOOR_REASON))
        return LeadScore(total=min(max(raw, 0), POSITIVE_SUM), profile=profile, parts=tuple(parts))
