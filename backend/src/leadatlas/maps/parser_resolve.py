"""Resolution of one path-table rule against one record (02-maps.md section 1.2)."""

from dataclasses import dataclass
from typing import Any

from leadatlas.maps.parser_payload import walk_values
from leadatlas.maps.parser_types import (
    MISSING,
    Anchor,
    FieldRule,
    ParserLimits,
    RecordCtx,
    dig,
)


@dataclass(frozen=True, slots=True)
class Outcome:
    """The value of one rule for one record, with its drift diagnostics."""

    value: object | None
    fallback: bool = False
    canary: bool = False
    mismatch: bool = False


def resolve(
    rule: FieldRule[Any], ctx: RecordCtx, resolved: dict[str, object], limits: ParserLimits
) -> Outcome:
    """Try the candidates in order; then derive; flag fallbacks, canaries and mismatches.

    A candidate whose value is present but fails the normalizer or validator counts as a
    rejection. When no candidate wins and at least one was rejected, the canary fires.
    When a candidate wins but the derived value differs, the field is ambiguous: ``None``.
    """
    rejected = 0
    winner: object | None = None
    win_index = -1
    for index, candidate in enumerate(rule.candidates):
        if ctx.kind not in candidate.kinds:
            continue
        anchor = ctx.business if candidate.anchor is Anchor.BUSINESS else ctx.root
        raw = dig(anchor, candidate.path)
        if raw is not MISSING and raw is not None and candidate.select is not None:
            raw = candidate.select(raw)
        if raw is MISSING or raw is None:
            continue
        if candidate.scan:
            value = _scan(raw, rule, ctx, limits)
            if value is None:
                continue
        else:
            value = rule.normalize(raw, ctx)
            if value is None or not rule.validate(value):
                rejected += 1
                continue
        winner, win_index = value, index
        break
    derived = rule.derive(resolved) if rule.derive is not None else None
    if winner is None:
        return Outcome(value=derived, canary=derived is None and rejected > 0)
    if derived is not None and derived != winner:
        return Outcome(value=None, mismatch=True)
    return Outcome(value=winner, fallback=win_index > 0)


def _scan(raw: object, rule: FieldRule[Any], ctx: RecordCtx, limits: ParserLimits) -> object:
    """The first string in the subtree that normalizes and validates, else ``None``."""
    for node in walk_values(raw, limits.scan_max_depth, limits.scan_max_nodes):
        if not isinstance(node, str):
            continue
        value = rule.normalize(node, ctx)
        if value is not None and rule.validate(value):
            return value
    return None
