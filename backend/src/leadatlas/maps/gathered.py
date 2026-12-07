"""``Gathered``: places of one collect call merged by dedup key, with diagnostics."""

from collections import Counter
from collections.abc import Iterable

from leadatlas.domain import BlockSignal, CellQuery, CollectResult, ParseResult, Place
from leadatlas.maps.limited_view import detect_limited_view
from leadatlas.maps.saturation import StopCause, saturation
from leadatlas.maps.tuning import MapsTuning

_PER_PAGE_CODES = ("raw_count:", "no_records")
"""Parser codes that describe one page only and say nothing once pages are merged."""


class Gathered:
    """Accumulates places (first record per dedup key wins unless ``replace``), drift counts
    and warning codes; ``result`` turns them into a ``CollectResult``."""

    def __init__(self, warnings: Iterable[str] = ()) -> None:
        self._places: dict[str, Place] = {}
        self.fallback_hits: Counter[str] = Counter()
        self.warnings: set[str] = set(warnings)
        self.pages = 0
        self._state_keys: frozenset[str] = frozenset()
        """Dedup keys of the search page's state blob, i.e. of its own first result page."""

    def __len__(self) -> int:
        return len(self._places)

    @property
    def places(self) -> tuple[Place, ...]:
        """Every place gathered so far, in first-seen order."""
        return tuple(self._places.values())

    def has(self, key: str) -> bool:
        """Whether a place with dedup key ``key`` was gathered."""
        return key in self._places

    def add_parsed(self, result: ParseResult) -> int:
        """Merge one parsed page; return how many dedup keys were new."""
        self.pages += 1
        self.fallback_hits.update(result.fallback_hits)
        self.warnings.update(w for w in result.warnings if not w.startswith(_PER_PAGE_CODES))
        return self.add_places(result.places)

    def add_state(self, result: ParseResult) -> int:
        """Merge the search page's state blob and remember its records as the page's own first."""
        if result.places:
            self._state_keys = _keys(result.places)
        return self.add_parsed(result)

    def is_preload(self, result: ParseResult) -> bool:
        """Whether ``result`` repeats exactly the state blob's records.

        A Maps page fetches its first results itself while loading; that response reaches the
        capture too. It is the same page as the state, not another one.
        """
        keys = _keys(result.places)
        return bool(keys) and keys == self._state_keys

    def add_places(self, places: Iterable[Place], *, replace: bool = False) -> int:
        """Merge places; with ``replace`` a later record wins on a shared key."""
        new = 0
        for place in places:
            key = place.ids.dedup_key()
            if key is None:
                continue
            if key not in self._places:
                new += 1
                self._places[key] = place
            elif replace:
                self._places[key] = place
        return new

    def result(
        self, query: CellQuery, cause: StopCause, block: BlockSignal | None, tuning: MapsTuning
    ) -> CollectResult:
        """The final result: saturation (02 §3.4) and the limited-view check (02 §9) applied."""
        places = self.places
        saturated, extra = saturation(
            query.cell,
            places,
            cause,
            threshold=query.saturation_threshold,
            min_in_cell=tuning.saturation_min_in_cell,
        )
        warnings = set(self.warnings) | set(extra)
        limited = detect_limited_view(places, min_batch=tuning.limited_view_min_batch)
        if limited is not None:
            warnings.add(limited.value)
        return CollectResult(
            places=places,
            saturated=saturated,
            pages_fetched=self.pages,
            block=block,
            warnings=tuple(sorted(warnings)),
            fallback_hits=dict(self.fallback_hits),
        )


def _keys(places: Iterable[Place]) -> frozenset[str]:
    return frozenset(key for key in (p.ids.dedup_key() for p in places) if key is not None)
