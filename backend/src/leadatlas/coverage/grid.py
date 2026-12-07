"""The adaptive quad grid planner (03-coverage-scoring.md A2, A4).

Pure: no I/O, no clock, no randomness. Equal inputs give equal outputs, including cell ids.
"""

from collections.abc import Callable

from leadatlas.coverage.cell_id import micro_cell_id
from leadatlas.coverage.config import CoverageSettings
from leadatlas.coverage.estimate import GridSummary, build_estimate
from leadatlas.coverage.geo import ZOOM_MAX, MicroBox, haversine_m, height_km, width_km
from leadatlas.coverage.tiling import Layout, derived_cell_km, layout_grid
from leadatlas.domain import Cell, CellId, GeoArea, GridOptions, InvalidInput, JobSpec, PlanEstimate

ZOOM_BANDS: tuple[tuple[float, int], ...] = (
    (0.3125, 18),
    (0.625, 17),
    (1.25, 16),
    (2.5, 15),
    (5.0, 14),
    (10.0, 13),
    (20.0, 12),
    (40.0, 11),
)
"""Upper bound (inclusive) of the longer cell side in km, and its zoom. Each band doubles, so
halving a cell moves it exactly one band (the ``zoom + 1`` rule of ``split``)."""
ZOOM_WIDEST = 10
"""Zoom for cells longer than the last band."""
M_PER_KM = 1000.0
CHILDREN_PER_SIDE = 2


def zoom_for_side_km(side_km: float) -> int:
    """Return the map zoom whose view slightly exceeds a cell with longer side ``side_km``."""
    for upper, zoom in ZOOM_BANDS:
        if side_km <= upper:
            return zoom
    return ZOOM_WIDEST


def cell_side_km(cell_box: MicroBox) -> float:
    """Return the longer side of a cell in km."""
    bbox = cell_box.to_bbox()
    return max(height_km(bbox), width_km(bbox))


def build_cell(box: MicroBox, zoom: int, depth: int, parent_id: CellId | None) -> Cell:
    """Return the cell with edges ``box``; its id follows from box, zoom and depth only."""
    bbox = box.to_bbox()
    return Cell(
        id=micro_cell_id(box, zoom, depth),
        bbox=bbox,
        center=bbox.center(),
        zoom=zoom,
        depth=depth,
        parent_id=parent_id,
    )


class QuadGridPlanner:
    """Plans the initial grid, splits saturated cells in four and estimates job cost.

    ``has_proxies`` only feeds the ``large_job_no_proxies`` estimate warning.
    """

    def __init__(self, settings: CoverageSettings, has_proxies: Callable[[], bool]) -> None:
        self._settings = settings
        self._has_proxies = has_proxies

    def initial_cells(self, area: GeoArea, options: GridOptions) -> tuple[Cell, ...]:
        """Return the initial cells, nearest to the area centre first.

        Cells tile the area box exactly (shared integer edges, no overlap, no margin); radius
        areas drop the cells that do not touch the circle. At most ``options.max_cells`` cells.
        """
        return self._cells(area, self._layout(area, options))

    def split(self, cell: Cell) -> tuple[Cell, ...]:
        """Return the four children of ``cell`` in the order SW, SE, NW, NE.

        The children cover the parent exactly. Raises ``InvalidInput`` when the cell is too
        narrow to halve, which cannot happen when ``can_split`` is honoured.
        """
        box = MicroBox.of(cell.bbox)
        mid_lat = (box.min_lat + box.max_lat) // CHILDREN_PER_SIDE
        mid_lng = (box.min_lng + box.max_lng) // CHILDREN_PER_SIDE
        if mid_lat in (box.min_lat, box.max_lat) or mid_lng in (box.min_lng, box.max_lng):
            msg = f"cell {cell.id} is too small to split"
            raise InvalidInput(msg)
        zoom = min(cell.zoom + 1, ZOOM_MAX)
        depth = cell.depth + 1
        quads = (
            MicroBox(box.min_lat, box.min_lng, mid_lat, mid_lng),
            MicroBox(box.min_lat, mid_lng, mid_lat, box.max_lng),
            MicroBox(mid_lat, box.min_lng, box.max_lat, mid_lng),
            MicroBox(mid_lat, mid_lng, box.max_lat, box.max_lng),
        )
        return tuple(build_cell(quad, zoom, depth, cell.id) for quad in quads)

    def can_split(self, cell: Cell, options: GridOptions) -> bool:
        """Return whether policy allows splitting ``cell``: depth below the limit and each child
        side at least ``coverage_min_cell_m``. The zoom cap alone never blocks a split."""
        shorter_m = min(height_km(cell.bbox), width_km(cell.bbox)) * M_PER_KM
        min_child_m = self._settings.coverage_min_cell_m
        return cell.depth < options.max_depth and shorter_m >= CHILDREN_PER_SIDE * min_child_m

    def estimate(self, area: GeoArea, spec: JobSpec) -> PlanEstimate:
        """Return the cell count, search count, duration range and warnings for ``spec``."""
        layout = self._layout(area, spec.grid)
        grid = GridSummary(layout.count, layout.requested_km, layout.cell_km)
        return build_estimate(area, spec, self._settings, grid, has_proxies=self._has_proxies())

    def _layout(self, area: GeoArea, options: GridOptions) -> Layout:
        s = self._settings
        start_km = derived_cell_km(
            area.bbox,
            per_side=s.coverage_target_cells_per_side,
            km_min=s.coverage_cell_km_min,
            km_max=s.coverage_cell_km_max,
            requested=options.initial_cell_km,
        )
        return layout_grid(area, options, start_km)

    @staticmethod
    def _cells(area: GeoArea, layout: Layout) -> tuple[Cell, ...]:
        zoom = zoom_for_side_km(cell_side_km(layout.cell_box(0, 0)))
        keyed: list[tuple[tuple[int, int, int], Cell]] = []
        for row, (start, stop) in enumerate(layout.kept):
            for col in range(start, stop):
                cell = build_cell(layout.cell_box(row, col), zoom, 0, None)
                keyed.append(((round(haversine_m(cell.center, area.center)), row, col), cell))
        keyed.sort(key=lambda item: item[0])
        return tuple(cell for _, cell in keyed)
