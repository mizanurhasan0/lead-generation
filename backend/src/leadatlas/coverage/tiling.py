"""Initial grid layout on integer micro-degree edges (03-coverage-scoring.md A2.1 steps 1-6).

Pure and deterministic. Cell objects are only built once the layout fits ``max_cells``, so a
huge area with tiny cells costs a count, not millions of objects.
"""

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass

from leadatlas.coverage.geo import (
    MicroBox,
    from_micro,
    haversine_m,
    height_km,
    to_micro,
    width_km,
    within_circle_m,
)
from leadatlas.domain import BBox, GeoArea, GeoPoint, GridOptions, InvalidInput

MAX_ROUNDS = 64
"""Upper bound of enlarge-and-retry rounds; the last round always uses a single cell."""
MIN_GROWTH = 1.05
"""Smallest growth factor per round, so the loop makes progress."""
CEIL_EPSILON = 1e-9
"""Keeps an exact multiple (e.g. 3.0000000001 cells) from adding a sliver row or column."""


@dataclass(frozen=True, slots=True)
class Layout:
    """Grid edges in micro-degrees plus the kept columns of every row.

    ``kept[r]`` is the half-open column range ``(start, stop)`` of row ``r``; rows and columns
    count from the south-west corner.
    """

    lat_edges: tuple[int, ...]
    lng_edges: tuple[int, ...]
    kept: tuple[tuple[int, int], ...]
    requested_km: float
    cell_km: float

    @property
    def count(self) -> int:
        """Number of kept cells."""
        return sum(stop - start for start, stop in self.kept)

    def cell_box(self, row: int, col: int) -> MicroBox:
        """Return the edges of cell ``(row, col)``."""
        return MicroBox(
            self.lat_edges[row],
            self.lng_edges[col],
            self.lat_edges[row + 1],
            self.lng_edges[col + 1],
        )


def split_edges(lo: int, hi: int, parts: int) -> tuple[int, ...]:
    """Divide ``lo..hi`` into ``parts`` integer intervals that share their edges."""
    return tuple(lo + (i * (hi - lo)) // parts for i in range(parts + 1))


def derived_cell_km(
    bbox: BBox, *, per_side: int, km_min: float, km_max: float, requested: float | None
) -> float:
    """Return the requested cell size, or one derived from the area clamped to the bounds."""
    if requested is not None:
        return requested
    longest = max(height_km(bbox), width_km(bbox))
    return min(max(longest / per_side, km_min), km_max)


def layout_grid(area: GeoArea, options: GridOptions, start_km: float) -> Layout:
    """Lay out the grid, enlarging cells until at most ``options.max_cells`` remain.

    Radius areas keep only the cells that touch the circle.
    """
    box = MicroBox.of(area.bbox)
    if box.min_lat >= box.max_lat or box.min_lng >= box.max_lng:
        msg = "area is smaller than one micro-degree"
        raise InvalidInput(msg)
    h, w = height_km(area.bbox), width_km(area.bbox)
    cell_km = start_km
    layout = _layout(area, box, cell_km, start_km)
    for round_no in range(1, MAX_ROUNDS):
        if layout.count <= options.max_cells:
            break
        cell_km *= max(MIN_GROWTH, math.sqrt(layout.count / options.max_cells))
        if round_no == MAX_ROUNDS - 1:
            cell_km = max(cell_km, h, w)
        layout = _layout(area, box, cell_km, start_km)
    return layout


def _layout(area: GeoArea, box: MicroBox, cell_km: float, start_km: float) -> Layout:
    h, w = height_km(area.bbox), width_km(area.bbox)
    rows = max(1, math.ceil(h / cell_km - CEIL_EPSILON))
    cols = max(1, math.ceil(w / cell_km - CEIL_EPSILON))
    lat_edges = split_edges(box.min_lat, box.max_lat, rows)
    lng_edges = split_edges(box.min_lng, box.max_lng, cols)
    if area.radius_m is None:
        kept = tuple((0, cols) for _ in range(rows))
    else:
        kept = tuple(
            _kept_columns(lat_edges[r], lat_edges[r + 1], lng_edges, area.center, area.radius_m)
            for r in range(rows)
        )
    return Layout(lat_edges, lng_edges, kept, start_km, cell_km)


def _touches(cell: MicroBox, c: GeoPoint, r: float) -> bool:
    # Same arithmetic as geo.cell_intersects_circle on the cell's degree box.
    lat = min(max(c.lat, from_micro(cell.min_lat)), from_micro(cell.max_lat))
    lng = min(max(c.lng, from_micro(cell.min_lng)), from_micro(cell.max_lng))
    return within_circle_m(haversine_m(c, GeoPoint(lat=lat, lng=lng)), r)


def _kept_columns(
    lat_lo: int, lat_hi: int, lng_edges: Sequence[int], center: GeoPoint, radius_m: float
) -> tuple[int, int]:
    """Return the contiguous column range of one row that touches the circle.

    Along a row the nearest-point distance falls towards the column nearest the centre and
    rises after it, so both ends are found by binary search.
    """
    cols = len(lng_edges) - 1

    def keep(col: int) -> bool:
        cell = MicroBox(lat_lo, lng_edges[col], lat_hi, lng_edges[col + 1])
        return _touches(cell, center, radius_m)

    nearest = min(max(bisect.bisect_right(lng_edges, to_micro(center.lng)) - 1, 0), cols - 1)
    if not keep(nearest):
        return (0, 0)
    lo, hi = 0, nearest  # first kept column lies in lo..hi
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if keep(mid) else (mid + 1, hi)
    start = lo
    lo, hi = nearest, cols - 1  # last kept column lies in lo..hi
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if keep(mid) else (lo, mid - 1)
    return (start, lo + 1)
