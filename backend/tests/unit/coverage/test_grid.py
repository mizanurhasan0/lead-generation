"""Initial grid: tiling, sizing, the cell cap, ordering and zoom (03 A2)."""

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from leadatlas.coverage import CoverageSettings, QuadGridPlanner, haversine_m, tiling
from leadatlas.coverage.geo import KM_PER_DEG_LAT, MicroBox, height_km, width_km
from leadatlas.coverage.grid import zoom_for_side_km
from leadatlas.coverage.tiling import MAX_ROUNDS, derived_cell_km, layout_grid
from leadatlas.domain import BBox, GeoArea, GridOptions, InvalidInput
from tests.unit.coverage.strategies import PLANNER, area_of, areas, micro_area

EXAMPLE = area_of(BBox(min_lat=23.70, min_lng=90.33, max_lat=23.90, max_lng=90.51))
SETTINGS = CoverageSettings()


def square_at_equator(side_km: float) -> GeoArea:
    half = side_km / KM_PER_DEG_LAT / 2
    return area_of(BBox(min_lat=-half, min_lng=-half, max_lat=half, max_lng=half))


def boxes(area: GeoArea, options: GridOptions) -> list[MicroBox]:
    return [MicroBox.of(c.bbox) for c in PLANNER.initial_cells(area, options)]


@given(areas(), st.integers(1, 120), st.none() | st.floats(0.2, 50))
@settings(deadline=None)
def test_initial_grid_tiles_bbox(area: GeoArea, max_cells: int, cell_km: float | None) -> None:
    cells = boxes(area, GridOptions(max_cells=max_cells, initial_cell_km=cell_km))
    outer = MicroBox.of(area.bbox)
    assert sum(micro_area(b) for b in cells) == micro_area(outer)
    for i, a in enumerate(cells):
        for b in cells[i + 1 :]:
            overlap_lat = min(a.max_lat, b.max_lat) - max(a.min_lat, b.min_lat)
            overlap_lng = min(a.max_lng, b.max_lng) - max(a.min_lng, b.min_lng)
            assert overlap_lat <= 0 or overlap_lng <= 0
    souths = {(b.min_lat, b.min_lng, b.max_lng) for b in cells}
    norths = {(b.max_lat, b.min_lng, b.max_lng) for b in cells}
    wests = {(b.min_lng, b.min_lat, b.max_lat) for b in cells}
    easts = {(b.max_lng, b.min_lat, b.max_lat) for b in cells}
    for b in cells:
        assert b.max_lat == outer.max_lat or (b.max_lat, b.min_lng, b.max_lng) in souths
        assert b.min_lat == outer.min_lat or (b.min_lat, b.min_lng, b.max_lng) in norths
        assert b.max_lng == outer.max_lng or (b.max_lng, b.min_lat, b.max_lat) in wests
        assert b.min_lng == outer.min_lng or (b.min_lng, b.min_lat, b.max_lat) in easts


def test_initial_grid_example() -> None:
    cells = PLANNER.initial_cells(EXAMPLE, GridOptions())
    lat_edges = [23_700_000, 23_766_666, 23_833_333, 23_900_000]
    lng_edges = [90_330_000, 90_390_000, 90_450_000, 90_510_000]
    order = [(1, 1), (1, 0), (1, 2), (0, 1), (2, 1), (2, 0), (2, 2), (0, 0), (0, 2)]
    expected = [
        MicroBox(lat_edges[r], lng_edges[c], lat_edges[r + 1], lng_edges[c + 1]) for r, c in order
    ]
    assert [MicroBox.of(c.bbox) for c in cells] == expected
    assert {c.zoom for c in cells} == {13}
    assert all(c.depth == 0 and c.parent_id is None for c in cells)
    assert all(c.center == c.bbox.center() for c in cells)
    assert cells[7].id == "c88b83246a27ed34f259"
    assert cells[0].id == "93f7fe74d830d0be5bbe"


@pytest.mark.parametrize(
    ("side_km", "cell_km", "count"),
    [(2.0, 2 / 3, 9), (1.0, 0.5, 4), (300.0, 20.0, 225), (0.3, 0.5, 1)],
)
def test_derived_cell_size_bounds(side_km: float, cell_km: float, count: int) -> None:
    area = square_at_equator(side_km)
    derived = derived_cell_km(area.bbox, per_side=3, km_min=0.5, km_max=20.0, requested=None)
    assert derived == pytest.approx(cell_km)
    assert len(PLANNER.initial_cells(area, GridOptions())) == count


def test_requested_cell_size_wins() -> None:
    assert derived_cell_km(EXAMPLE.bbox, per_side=3, km_min=0.5, km_max=20, requested=2.0) == 2.0
    assert len(PLANNER.initial_cells(EXAMPLE, GridOptions(initial_cell_km=11.2))) == 4


@given(
    areas(max_side_u=4 * 1_000_000),
    st.integers(1, 300),
    st.none() | st.floats(0.2, 50),
    st.booleans(),
)
@settings(deadline=None, max_examples=60)
def test_max_cells_clamp(
    area: GeoArea, max_cells: int, cell_km: float | None, as_radius: bool
) -> None:
    if as_radius:
        radius = int(min(height_km(area.bbox), width_km(area.bbox)) * 500)
        area = area.model_copy(update={"radius_m": min(max(radius, 100), 200_000)})
    options = GridOptions(max_cells=max_cells, initial_cell_km=cell_km)
    cells = PLANNER.initial_cells(area, options)
    assert 1 <= len(cells) <= max_cells
    start = derived_cell_km(area.bbox, per_side=3, km_min=0.5, km_max=20.0, requested=cell_km)
    rows = max(1, math.ceil(height_km(area.bbox) / start - 1e-9))
    cols = max(1, math.ceil(width_km(area.bbox) / start - 1e-9))
    spec_cap_hit = any(w.startswith("cell_cap_hit:") for w in _estimate_warnings(area, options))
    if not as_radius:
        assert spec_cap_hit == (rows * cols > max_cells)


def _estimate_warnings(area: GeoArea, options: GridOptions) -> tuple[str, ...]:
    from leadatlas.domain import BBoxLocation, JobSpec  # noqa: PLC0415 - local to this helper

    spec = JobSpec(
        name="n", keywords=("cafe",), location=BBoxLocation(bbox=area.bbox), grid=options
    )
    return PLANNER.estimate(area, spec).warnings


@given(areas(), st.integers(1, 200))
@settings(deadline=None)
def test_order_nearest_first(area: GeoArea, max_cells: int) -> None:
    options = GridOptions(max_cells=max_cells)
    cells = PLANNER.initial_cells(area, options)
    distances = [round(haversine_m(c.center, area.center)) for c in cells]
    assert distances == sorted(distances)
    assert PLANNER.initial_cells(area, options) == cells
    assert len({c.id for c in cells}) == len(cells)


@pytest.mark.parametrize(
    ("edge", "inside", "outside"),
    [
        (0.3125, 18, 17),
        (0.625, 17, 16),
        (1.25, 16, 15),
        (2.5, 15, 14),
        (5.0, 14, 13),
        (10.0, 13, 12),
        (20.0, 12, 11),
        (40.0, 11, 10),
    ],
)
def test_zoom_table(edge: float, inside: int, outside: int) -> None:
    assert zoom_for_side_km(edge) == inside
    assert zoom_for_side_km(edge * (1 - 1e-9)) == inside
    assert zoom_for_side_km(edge * (1 + 1e-9)) == outside


def test_zoom_extremes() -> None:
    assert zoom_for_side_km(0.01) == 18
    assert zoom_for_side_km(500.0) == 10


@given(st.floats(0.001, 80))
def test_halving_moves_one_band(side: float) -> None:
    # Above 80 km both the cell and its children are wider than the widest band (zoom 10).
    assert zoom_for_side_km(side / 2) == min(zoom_for_side_km(side) + 1, 18)


def test_layout_enlarges_until_the_cap_fits() -> None:
    area = square_at_equator(100.0)
    layout = layout_grid(area, GridOptions(max_cells=1), 0.2)
    assert layout.count == 1
    assert layout.requested_km == 0.2
    assert layout.cell_km >= 100.0
    assert MAX_ROUNDS == 64


def test_last_round_always_fits_one_cell(monkeypatch: pytest.MonkeyPatch) -> None:
    # With a single enlarge round left, the planner jumps straight to one cell.
    monkeypatch.setattr(tiling, "MAX_ROUNDS", 2)
    monkeypatch.setattr(tiling, "MIN_GROWTH", 1.0)
    area = square_at_equator(100.0)
    layout = layout_grid(area, GridOptions(max_cells=1), 0.2)
    assert (layout.count, len(layout.lat_edges), len(layout.lng_edges)) == (1, 2, 2)


def test_degenerate_area_is_rejected() -> None:
    area = area_of(BBox(min_lat=10.0, min_lng=10.0, max_lat=10.0000001, max_lng=10.1))
    with pytest.raises(InvalidInput, match="micro-degree"):
        PLANNER.initial_cells(area, GridOptions())


def test_planner_is_deterministic_across_instances() -> None:
    other = QuadGridPlanner(SETTINGS, lambda: True)
    assert other.initial_cells(EXAMPLE, GridOptions()) == PLANNER.initial_cells(
        EXAMPLE, GridOptions()
    )
