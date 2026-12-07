"""Fakes for the maps ports: ``ScriptedCollector`` and ``FakeDetailEnricher``."""

from collections import defaultdict
from collections.abc import Mapping, Sequence

from leadatlas.domain import (
    BlockSignal,
    CellId,
    CellQuery,
    CollectMode,
    CollectResult,
    DetailResult,
    Place,
)

EMPTY_COLLECT_RESULT = CollectResult(
    places=(), saturated=False, pages_fetched=0, block=None, warnings=()
)
"""What ``ScriptedCollector`` returns for a cell without a script."""

type CollectScript = CollectResult | Sequence[CollectResult]


class ScriptedCollector:
    """Returns a preset ``CollectResult`` per cell id and records every query.

    A cell may map to one result (returned on every call) or a sequence (one per call, the
    last repeating). Unscripted cells give ``EMPTY_COLLECT_RESULT``.
    """

    mode: CollectMode

    def __init__(
        self,
        script: Mapping[CellId, CollectScript] | None = None,
        *,
        mode: CollectMode = CollectMode.FAST,
    ) -> None:
        self.mode = mode
        self._script = dict(script or {})
        self._calls_per_cell: defaultdict[CellId, int] = defaultdict(int)
        self.queries: list[CellQuery] = []

    async def collect(self, query: CellQuery) -> CollectResult:
        """Return the scripted result for ``query.cell.id``."""
        self.queries.append(query)
        cell_id = query.cell.id
        entry = self._script.get(cell_id)
        if entry is None:
            return EMPTY_COLLECT_RESULT
        if isinstance(entry, CollectResult):
            return entry
        call_index = self._calls_per_cell[cell_id]
        self._calls_per_cell[cell_id] += 1
        return entry[min(call_index, len(entry) - 1)]


class FakeDetailEnricher:
    """Fills needed, still-empty fields from per-place details keyed by ``dedup_key()``.

    With ``block`` set every call returns the place unchanged together with that block.
    """

    def __init__(
        self,
        details: Mapping[str, Mapping[str, object]] | None = None,
        *,
        block: BlockSignal | None = None,
    ) -> None:
        self._details = dict(details or {})
        self._block = block
        self.calls: list[tuple[Place, frozenset[str]]] = []

    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        """Return ``place`` with the scripted values of its needed, unknown fields."""
        self.calls.append((place, needed))
        if self._block is not None:
            return DetailResult(place=place, filled=frozenset(), block=self._block)
        key = place.ids.dedup_key()
        available = self._details.get(key, {}) if key is not None else {}
        current = place.model_dump()
        fills = {
            name: value
            for name, value in available.items()
            if name in needed and current.get(name) is None and value is not None
        }
        if not fills:
            return DetailResult(place=place, filled=frozenset(), block=None)
        merged = Place.model_validate({**current, **fills})
        return DetailResult(place=merged, filled=frozenset(fills), block=None)
