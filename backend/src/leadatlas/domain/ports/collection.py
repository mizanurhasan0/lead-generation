"""Maps and coverage ports (01-contracts.md sections 4.2 and 4.3)."""

from typing import Protocol

from leadatlas.domain.enums import CollectMode, PlaceSource
from leadatlas.domain.models import (
    Cell,
    CellQuery,
    CollectResult,
    DetailResult,
    GeoArea,
    GridOptions,
    JobSpec,
    LocationSpec,
    ParseResult,
    Place,
    PlanEstimate,
)

# ---------------------------------------------------------------- 4.2 maps


class PlaceParser(Protocol):
    """Parses raw Google payloads into places (``maps``, pure)."""

    def parse_search(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        """Parse a search payload; ``source`` is stamped on every place (``None`` = default)."""

    def parse_place(self, raw: str, *, source: PlaceSource | None = None) -> ParseResult:
        """Parse a single-place payload; the result holds 0 or 1 place."""


class PlaceCollector(Protocol):
    """Runs one search over one cell (``maps``)."""

    mode: CollectMode

    async def collect(self, query: CellQuery) -> CollectResult:
        """Collect places; remote conditions are returned in ``block``, never raised.

        The only remote exception is ``FormatChanged``.
        """


class DetailEnricher(Protocol):
    """Fills missing place fields from the place's detail view (``maps``)."""

    async def enrich(self, place: Place, needed: frozenset[str]) -> DetailResult:
        """Try to fill the ``needed`` fields of ``place``."""


# ---------------------------------------------------------------- 4.3 coverage


class Geocoder(Protocol):
    """Resolves location input to an area (``coverage``)."""

    async def resolve(self, location: LocationSpec) -> GeoArea:
        """Resolve ``location``.

        Raises ``LocationNotFound`` when nothing matches, ``InvalidInput`` when the area breaks
        the size limits and ``GeocoderUnavailable`` when the geocoder cannot answer.
        """


class GridPlanner(Protocol):
    """Plans the adaptive search grid (``coverage``, pure)."""

    def initial_cells(self, area: GeoArea, options: GridOptions) -> tuple[Cell, ...]:
        """Return the initial grid over ``area``."""

    def split(self, cell: Cell) -> tuple[Cell, ...]:
        """Return exactly four children of ``cell``."""

    def can_split(self, cell: Cell, options: GridOptions) -> bool:
        """Return whether ``cell`` may be split under the depth limit and the size floor."""

    def estimate(self, area: GeoArea, spec: JobSpec) -> PlanEstimate:
        """Estimate the cost of running ``spec`` over ``area``."""


class GeocodeCache(Protocol):
    """Persistent cache of resolved city areas (``storage``)."""

    async def get(self, key: str, max_age_s: int) -> GeoArea | None:
        """Return the area stored under ``key`` if it is at most ``max_age_s`` old."""

    async def put(self, key: str, area: GeoArea) -> None:
        """Store ``area`` under ``key``, replacing any earlier entry."""
