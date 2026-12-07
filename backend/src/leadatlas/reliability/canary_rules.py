"""Pure canary assertions and fill-rate maths (06 B5.3).

Field names follow ``canary_min_fill``: plain ``Place`` attributes, a dotted path into a nested
model (``address.full``), or ``ids`` meaning "any id is known".
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from leadatlas.domain import (
    CanaryFill,
    CanaryOutcome,
    CollectResult,
    ConfigError,
    Place,
    Settings,
)

IDS_FIELD = "ids"
WARNINGS_PER_PLACE_MAX = 0.2
"""A6: parser warnings may not exceed this share of the places (06 B5.3)."""

_OUTCOME_RANK = {CanaryOutcome.PASS: 0, CanaryOutcome.WARN: 1, CanaryOutcome.FAIL: 2}


def field_present(place: Place, name: str) -> bool:
    """Whether ``place`` has a non-null value for the tracked field ``name``."""
    if name == IDS_FIELD:
        return place.ids.dedup_key() is not None
    value: object = place
    for part in name.split("."):
        value = getattr(value, part, None)
        if value is None:
            return False
    return True


def check_field_names(names: Iterable[str]) -> None:
    """Raise ``ConfigError`` for a tracked field name that ``Place`` does not have."""
    for name in names:
        if name == IDS_FIELD:
            continue
        model: object = Place
        for part in name.split("."):
            fields = getattr(model, "model_fields", None)
            if not isinstance(fields, Mapping) or part not in fields:
                msg = f"canary_min_fill names unknown place field {name!r}"
                raise ConfigError(msg)
            model = fields[part].annotation


def tracked_fields(fill: CanaryFill) -> tuple[str, ...]:
    """The critical then important field names of ``fill``, validated against ``Place``."""
    names = (*fill.critical, *(n for n in fill.important if n not in fill.critical))
    check_field_names(names)
    return names


def fill_counts(places: Sequence[Place], fields: Iterable[str]) -> dict[str, int]:
    """Field name mapped to the number of places with a non-null value."""
    return {name: sum(1 for p in places if field_present(p, name)) for name in fields}


def ratio(count: int, places: int) -> float:
    """``count / places`` clamped to 0..1; 0 when there are no places."""
    if places <= 0:
        return 0.0
    return min(max(count / places, 0.0), 1.0)


@dataclass(frozen=True, slots=True)
class CanaryThresholds:
    """Assertion thresholds A2 to A6."""

    min_places: int
    critical: Mapping[str, float]
    important: Mapping[str, float]
    max_fallback_ratio: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "CanaryThresholds":
        """Read the thresholds from ``canary_*`` settings; unknown field names fail."""
        tracked_fields(settings.canary_min_fill)
        return cls(
            min_places=settings.canary_min_places,
            critical=settings.canary_min_fill.critical,
            important=settings.canary_min_fill.important,
            max_fallback_ratio=settings.canary_max_fallback_ratio,
        )

    @property
    def fields(self) -> tuple[str, ...]:
        """Every tracked field, critical first."""
        return (*self.critical, *(n for n in self.important if n not in self.critical))


@dataclass(frozen=True, slots=True)
class CanaryVerdict:
    """Outcome of the assertions plus the rates they were computed from."""

    outcome: CanaryOutcome
    reasons: tuple[str, ...]
    fill_rates: Mapping[str, float]
    fallback_ratios: Mapping[str, float]


def worst(a: CanaryOutcome, b: CanaryOutcome) -> CanaryOutcome:
    """The more severe of two ``PASS`` / ``WARN`` / ``FAIL`` outcomes."""
    return a if _OUTCOME_RANK[a] >= _OUTCOME_RANK[b] else b


def evaluate(result: CollectResult, thresholds: CanaryThresholds) -> CanaryVerdict:
    """Apply assertions A1 to A6 of 06 B5.3; the outcome is the worst violation."""
    places = result.places
    total = len(places)
    counts = fill_counts(places, thresholds.fields)
    fill_rates = {name: ratio(n, total) for name, n in counts.items()}
    fallback = {name: ratio(n, total) for name, n in result.fallback_hits.items()}
    if result.block is not None:
        reason = f"blocked:{result.block.kind}"
        return CanaryVerdict(CanaryOutcome.BLOCKED, (reason,), fill_rates, fallback)
    outcome = CanaryOutcome.PASS
    reasons: list[str] = []

    def violate(level: CanaryOutcome, reason: str) -> None:
        nonlocal outcome
        outcome = worst(outcome, level)
        reasons.append(reason)

    if total < thresholds.min_places:
        violate(CanaryOutcome.FAIL, f"places:{total}<{thresholds.min_places}")
    if total > 0:
        for level, table in (
            (CanaryOutcome.FAIL, thresholds.critical),
            (CanaryOutcome.WARN, thresholds.important),
        ):
            for name, minimum in table.items():
                if fill_rates[name] < minimum:
                    violate(level, f"fill:{name}={fill_rates[name]:.2f}<{minimum:.2f}")
    for name, value in sorted(fallback.items()):
        if value > thresholds.max_fallback_ratio:
            violate(
                CanaryOutcome.WARN,
                f"fallback:{name}={value:.2f}>{thresholds.max_fallback_ratio:.2f}",
            )
    if len(result.warnings) > WARNINGS_PER_PLACE_MAX * total:
        violate(CanaryOutcome.WARN, f"warnings:{len(result.warnings)}")
    return CanaryVerdict(outcome, tuple(reasons), fill_rates, fallback)
