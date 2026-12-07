"""``GooglePlaceParser``: the pure ``PlaceParser`` implementation (02-maps.md section 2)."""

from collections.abc import Sequence
from typing import Any

from leadatlas.domain import Clock, FormatChanged, ParseResult, PlaceSource
from leadatlas.maps.parser_build import BuildInput, BuildStats, build_places
from leadatlas.maps.parser_payload import decode_payload, locate_place, locate_search
from leadatlas.maps.parser_types import FieldRule, ParserLimits, PayloadKind
from leadatlas.maps.paths import PATH_TABLE

LOCATOR_KEY = "_locator"
"""Pseudo-field counted when the primary record locator failed (02 §1.2)."""
RECORD_KEY = "_record"
"""Pseudo-field counted per record found only by the secondary detection rule."""
_UNUSABLE = ("no_name", "no_id")


class GooglePlaceParser:
    """Parses Google Maps payloads into places; no I/O, deterministic for a fixed clock.

    Remote format problems that make a payload unusable raise ``FormatChanged``; everything
    else (dropped records, implausible values, layout drift) is reported in the result's
    ``warnings`` and ``fallback_hits``. Warnings are machine codes, never scraped text.
    """

    def __init__(
        self,
        clock: Clock,
        table: Sequence[FieldRule[Any]] = PATH_TABLE,
        limits: ParserLimits | None = None,
    ) -> None:
        self._clock = clock
        self._table = tuple(table)
        self._limits = limits if limits is not None else ParserLimits()

    def parse_search(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        """Parse a fast-search response, search state or scroll response.

        Places are stamped with ``source`` (default ``FAST_SEARCH``). ``raw_count`` is the
        number of business entries in the located container (sponsored entries excluded).
        """
        return self._parse(
            raw, PayloadKind.SEARCH, PlaceSource.FAST_SEARCH if source is None else source
        )

    def parse_place(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        """Parse a single-place payload; the result holds 0 or 1 place.

        Places are stamped with ``source`` (default ``PLACE_STATE``).
        """
        return self._parse(
            raw, PayloadKind.PLACE, PlaceSource.PLACE_STATE if source is None else source
        )

    def _parse(self, raw: str, kind: PayloadKind, source: PlaceSource) -> ParseResult:
        limits = self._limits
        decoded = decode_payload(raw, kind, limits)
        locate = locate_search if kind is PayloadKind.SEARCH else locate_place
        located = locate(decoded.root, limits)
        warnings = decoded.warnings | located.warnings
        detected = len(located.records)
        if detected == 0:
            if len(raw) >= limits.large_payload_chars:
                raise FormatChanged("no_records_in_large_payload")
            warnings.add("no_records")
        spec = BuildInput(decoded.root, kind, source, self._clock.now(), self._table, limits)
        stats = BuildStats()
        places = build_places(located.records, spec, stats)
        unusable = sum(stats.dropped[reason] for reason in _UNUSABLE)
        if detected >= limits.unusable_min_records and unusable == detected:
            raise FormatChanged("all_records_unusable")
        hits = dict(stats.fallback_hits)
        locator_hits = decoded.locator_fallbacks + int(located.locator_fallback)
        if locator_hits:
            hits[LOCATOR_KEY] = locator_hits
        if located.secondary_hits:
            hits[RECORD_KEY] = located.secondary_hits
        warnings |= _codes(stats, len(places), limits)
        if kind is PayloadKind.SEARCH:
            warnings.add(f"raw_count:{detected}")
        return ParseResult(
            places=tuple(places),
            raw_count=detected,
            warnings=tuple(sorted(warnings)),
            fallback_hits=hits,
        )


def _codes(stats: BuildStats, parsed: int, limits: ParserLimits) -> set[str]:
    """Aggregated warning codes (02 §2.10)."""
    codes: set[str] = set()
    for reason, count in stats.dropped.items():
        prefix = "record_error" if reason == "record_error" else f"record_dropped:{reason}"
        codes.add(f"{prefix}:{count}")
    codes.update(f"rule_error:{name}:{count}" for name, count in stats.rule_errors.items())
    codes.update(f"canary:{name}:{count}" for name, count in stats.canary.items())
    if stats.duplicates:
        codes.add(f"duplicate:{stats.duplicates}")
    if parsed >= limits.field_dead_min_places:
        codes.update(
            f"field_dead:{name}"
            for name, count in stats.unresolved_dense.items()
            if count == parsed
        )
    return codes
