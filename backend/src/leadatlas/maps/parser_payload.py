"""Payload envelope handling and record location (02-maps.md sections 2.2 to 2.4).

Every walk here is iterative with explicit depth and node budgets, so hostile or
malformed input can neither recurse deeply nor run for long.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum

from leadatlas.domain import FormatChanged
from leadatlas.maps.parser_types import ParserLimits, PayloadKind, dig
from leadatlas.maps.parser_validators import data_id_ok, place_id_ok
from leadatlas.maps.paths import (
    DATA_ID_SLOT,
    ENTRY_BUSINESS,
    LEGACY_BUSINESS,
    LEGACY_CONTAINER,
    LEGACY_HEADER_ITEMS,
    NAME_SLOT,
    PLACE_BUSINESS,
    PLACE_EMBEDDED,
    PLACE_ID_SLOT,
    SEARCH_RECORDS,
)

ANTI_JSON_PREFIX = ")]}'"
_BOM = "\ufeff"
_JSON_STARTS = ("[", "{")
_DECODER = json.JSONDecoder()
# Trailing text is inspected only up to this many chars per allowed char.
_TRAILING_SCAN_FACTOR = 64


@dataclass(slots=True)
class Decoded:
    """A decoded payload root plus envelope diagnostics."""

    root: object
    warnings: set[str] = field(default_factory=set[str])
    locator_fallbacks: int = 0


@dataclass(slots=True)
class Located:
    """Business arrays found in a payload."""

    records: list[list[object]] = field(default_factory=list[list[object]])
    secondary_hits: int = 0
    locator_fallback: bool = False
    warnings: set[str] = field(default_factory=set[str])

    def add(self, record: list[object], rule: "RecordRule") -> None:
        """Keep one detected record."""
        self.records.append(record)
        self.secondary_hits += int(rule is RecordRule.SECONDARY)


class RecordRule(Enum):
    """Which detection rule recognised a business array (02 §2.4)."""

    PRIMARY = "primary"
    SECONDARY = "secondary"


def decode_payload(raw: str, kind: PayloadKind, limits: ParserLimits) -> Decoded:
    """Strip the prefix, decode JSON and unwrap nested prefixed payloads.

    Raises ``FormatChanged`` for oversized, empty, non-JSON or undecodable input.
    """
    if len(raw) > limits.max_payload_chars:
        raise FormatChanged("payload_too_large")
    text = raw.lstrip().lstrip(_BOM).lstrip()
    if not text:
        raise FormatChanged("empty_payload")
    decoded = Decoded(root=None)
    decoded.root = _decode_json(text, limits, decoded.warnings)
    for _ in range(limits.envelope_max_levels):
        inner, from_longest = _choose_embedded(decoded.root, kind, limits)
        if inner is None:
            break
        decoded.locator_fallbacks += int(from_longest)
        decoded.root = _decode_json(inner, limits, decoded.warnings)
    return decoded


def _decode_json(text: str, limits: ParserLimits, warnings: set[str]) -> object:
    if text.startswith(ANTI_JSON_PREFIX):
        rest = text[len(ANTI_JSON_PREFIX) :]
        if rest.lstrip().startswith(_JSON_STARTS):
            text = rest.lstrip()
        else:
            newline = rest.find("\n")
            text = rest[newline + 1 :].lstrip() if newline >= 0 else rest
    if not text.startswith(_JSON_STARTS):
        raise FormatChanged("not_json")
    try:
        value, end = _DECODER.raw_decode(text)
    except (ValueError, RecursionError) as exc:
        raise FormatChanged("bad_json") from exc
    trailing = text[end : end + limits.trailing_data_chars * _TRAILING_SCAN_FACTOR]
    if len("".join(trailing.split())) > limits.trailing_data_chars:
        warnings.add("trailing_data")
    return value


def _choose_embedded(
    root: object, kind: PayloadKind, limits: ParserLimits
) -> tuple[str | None, bool]:
    """The embedded payload string to decode next, and whether it was the "longest" guess."""
    if kind is PayloadKind.PLACE:
        for path in PLACE_EMBEDDED:
            value = _embedded(dig(root, path), limits)
            if value is not None:
                return value, False
    longest: str | None = None
    for node in walk_values(root, limits.embedded_max_depth, limits.embedded_max_nodes):
        value = _embedded(node, limits)
        if value is not None and (longest is None or len(value) > len(longest)):
            longest = value
    return longest, longest is not None and kind is PayloadKind.PLACE


def _embedded(value: object, limits: ParserLimits) -> str | None:
    if (
        isinstance(value, str)
        and len(value) > limits.embedded_min_chars
        and value.startswith(ANTI_JSON_PREFIX)
    ):
        return value
    return None


def walk_values(root: object, max_depth: int, max_nodes: int) -> Iterator[object]:
    """Pre-order over lists and dict values, within the given depth and node budget."""
    stack: list[tuple[object, int]] = [(root, 0)]
    visited = 0
    while stack and visited < max_nodes:
        node, depth = stack.pop()
        visited += 1
        yield node
        if depth < max_depth:
            stack.extend((child, depth + 1) for child in reversed(_children(node)))


def _children(node: object) -> list[object]:
    if isinstance(node, list):
        return node
    if isinstance(node, dict):
        return list(node.values())
    return []


# ---------------------------------------------------------------- record detection


def detect_record(node: object) -> tuple[list[object], RecordRule] | None:
    """The node as a business array with the rule that recognised it, or ``None``.

    Primary rule: slot 10 holds a valid data id. Secondary (drift guard): slot 78 holds a
    valid place id and slot 11 a non-empty name.
    """
    if not isinstance(node, list):
        return None
    data_id = dig(node, DATA_ID_SLOT)
    if isinstance(data_id, str) and data_id_ok(data_id):
        return node, RecordRule.PRIMARY
    place_id = dig(node, PLACE_ID_SLOT)
    name = dig(node, NAME_SLOT)
    if isinstance(place_id, str) and place_id_ok(place_id) and isinstance(name, str):
        return (node, RecordRule.SECONDARY) if name.strip() else None
    return None


def _collect(candidates: list[object], limits: ParserLimits, found: Located) -> None:
    for node in candidates:
        hit = detect_record(node)
        if hit is None:
            continue
        if len(found.records) == limits.max_records:
            found.warnings.add("truncated:records")
            return
        found.add(*hit)


def locate_search(root: object, limits: ParserLimits) -> Located:
    """``root[64][i][1]`` first, then the legacy container, then the generic walk."""
    entries = dig(root, SEARCH_RECORDS)
    if isinstance(entries, list):
        found = Located()
        _collect([dig(entry, ENTRY_BUSINESS) for entry in entries], limits, found)
        if found.records:
            return found
    items = dig(root, LEGACY_CONTAINER)
    if isinstance(items, list):
        found = Located(locator_fallback=True)
        legacy = items[LEGACY_HEADER_ITEMS:]
        _collect([dig(item, LEGACY_BUSINESS) for item in legacy], limits, found)
        if found.records:
            return found
    found = walk_records(root, limits, first_only=False)
    found.locator_fallback = bool(found.records)
    return found


def locate_place(root: object, limits: ParserLimits) -> Located:
    """``root[6]`` first, then the first record of the generic walk in document order."""
    hit = detect_record(dig(root, PLACE_BUSINESS))
    if hit is not None:
        found = Located()
        found.add(*hit)
        return found
    found = walk_records(root, limits, first_only=True)
    found.locator_fallback = bool(found.records)
    return found


def walk_records(root: object, limits: ParserLimits, *, first_only: bool) -> Located:
    """Generic walk: collect business arrays, never descending into a collected record."""
    found = Located()
    stack: list[tuple[object, int]] = [(root, 0)]
    visited = 0
    while stack:
        if visited >= limits.walk_max_nodes:
            found.warnings.add("walk_budget_exhausted")
            break
        node, depth = stack.pop()
        visited += 1
        hit = detect_record(node)
        if hit is not None:
            if len(found.records) == limits.max_records:
                found.warnings.add("truncated:records")
                break
            found.add(*hit)
            if first_only:
                break
            continue
        if depth < limits.walk_max_depth:
            stack.extend((child, depth + 1) for child in reversed(_children(node)))
    return found
