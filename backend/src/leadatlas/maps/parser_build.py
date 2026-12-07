"""Turning located business arrays into ``Place`` models (02-maps.md section 2.5)."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from leadatlas.domain import Place, PlaceIds, PlaceSource
from leadatlas.maps.parser_resolve import resolve
from leadatlas.maps.parser_types import FieldRule, ParserLimits, PayloadKind, RecordCtx

_NESTED = ("ids", "address")


@dataclass(slots=True)
class BuildStats:
    """Diagnostics aggregated over all records of one payload."""

    fallback_hits: Counter[str] = field(default_factory=Counter[str])
    canary: Counter[str] = field(default_factory=Counter[str])
    rule_errors: Counter[str] = field(default_factory=Counter[str])
    dropped: Counter[str] = field(default_factory=Counter[str])
    unresolved_dense: Counter[str] = field(default_factory=Counter[str])
    duplicates: int = 0


@dataclass(frozen=True, slots=True)
class BuildInput:
    """Everything that is the same for every record of one payload."""

    root: object
    kind: PayloadKind
    source: PlaceSource
    fetched_at: datetime
    table: Sequence[FieldRule[Any]]
    limits: ParserLimits


@dataclass(frozen=True, slots=True)
class _Built:
    key: str
    place: Place
    unresolved_dense: frozenset[str]


def build_places(
    records: Sequence[list[object]], spec: BuildInput, stats: BuildStats
) -> list[Place]:
    """Build one place per record; the first record per dedup key wins.

    A record that raises outside a rule is dropped as ``record_error``; it never aborts
    the payload.
    """
    places: dict[str, Place] = {}
    for business in records:
        try:
            built = _build_one(business, spec, stats)
        except Exception:  # 02 §2.5: one bad record must not abort the payload
            stats.dropped["record_error"] += 1
            continue
        if built is None:
            continue
        if built.key in places:
            stats.duplicates += 1
            continue
        places[built.key] = built.place
        stats.unresolved_dense.update(built.unresolved_dense)
    return list(places.values())


def _build_one(business: list[object], spec: BuildInput, stats: BuildStats) -> _Built | None:
    resolved: dict[str, object] = {}
    for rule in spec.table:
        name = resolved.get("name")
        ctx = RecordCtx(business, spec.root, spec.kind, name if isinstance(name, str) else None)
        try:
            outcome = resolve(rule, ctx, resolved, spec.limits)
        except Exception:  # 02 §2.5: a failing rule yields None for that field
            stats.rule_errors[rule.field] += 1
            continue
        if outcome.fallback:
            stats.fallback_hits[rule.field] += 1
        if outcome.canary:
            stats.canary[rule.field] += 1
        if outcome.mismatch:
            stats.canary[f"{rule.field}_mismatch"] += 1
        if outcome.value is not None:
            resolved[rule.field] = outcome.value
    return _to_place(resolved, spec, stats)


def _to_place(resolved: dict[str, object], spec: BuildInput, stats: BuildStats) -> _Built | None:
    if "name" not in resolved:
        stats.dropped["no_name"] += 1
        return None
    data: dict[str, Any] = {part: {} for part in _NESTED}
    for name, value in resolved.items():
        head, _, tail = name.partition(".")
        if tail and head in _NESTED:
            data[head][tail] = value
        else:
            data[name] = value
    data["source"] = spec.source
    data["fetched_at"] = spec.fetched_at
    try:
        key = PlaceIds.model_validate(data["ids"]).dedup_key()
        if key is None:
            stats.dropped["no_id"] += 1
            return None
        place = Place.model_validate(data)
    except ValidationError:
        stats.dropped["record_error"] += 1
        return None
    unresolved = frozenset(r.field for r in spec.table if r.dense and r.field not in resolved)
    return _Built(key, place, unresolved)
