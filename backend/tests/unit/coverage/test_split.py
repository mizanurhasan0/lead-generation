"""Cell ids, adaptive split and the split policy (03 A3, A4)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from leadatlas.coverage import CoverageSettings, QuadGridPlanner, make_cell_id
from leadatlas.coverage.cell_id import micro_cell_id
from leadatlas.coverage.geo import KM_PER_DEG_LAT, MicroBox, from_micro, to_micro
from leadatlas.coverage.grid import build_cell, cell_side_km, zoom_for_side_km
from leadatlas.domain import BBox, Cell, CellId, GridOptions, InvalidInput
from tests.unit.coverage.strategies import PLANNER, areas, cell_side_ok, micro_area, micro_boxes

CELL_ID_VECTORS = [
    (MicroBox(23_700_000, 90_330_000, 23_900_000, 90_510_000), 12, 0, "9fad258a3eab19a66b76"),
    (MicroBox(23_700_000, 90_330_000, 23_766_666, 90_390_000), 13, 0, "c88b83246a27ed34f259"),
    (MicroBox(23_766_666, 90_390_000, 23_833_333, 90_450_000), 13, 0, "93f7fe74d830d0be5bbe"),
    (MicroBox(23_700_000, 90_330_000, 23_733_333, 90_360_000), 14, 1, "5c8f207270caef185939"),
    (MicroBox(-33_900_000, -70_750_000, -33_300_000, -70_500_000), 12, 0, "8a174c58677613696279"),
]


@pytest.mark.parametrize(("box", "zoom", "depth", "expected"), CELL_ID_VECTORS)
def test_cell_id_vectors(box: MicroBox, zoom: int, depth: int, expected: str) -> None:
    assert micro_cell_id(box, zoom, depth) == expected
    assert make_cell_id(box.to_bbox(), zoom, depth) == expected


@given(micro_boxes(), st.integers(10, 18), st.integers(0, 8))
def test_cell_id_stable(box: MicroBox, zoom: int, depth: int) -> None:
    bbox = box.to_bbox()
    cell_id = make_cell_id(bbox, zoom, depth)
    assert len(cell_id) == 20
    assert all(ch in "0123456789abcdef" for ch in cell_id)
    round_trip = BBox.model_validate_json(bbox.model_dump_json())
    assert make_cell_id(round_trip, zoom, depth) == cell_id
    assert (
        MicroBox(
            *(to_micro(from_micro(u)) for u in (box.min_lat, box.min_lng, box.max_lat, box.max_lng))
        )
        == box
    )
    assert make_cell_id(bbox, zoom + 1, depth) != cell_id
    assert make_cell_id(bbox, zoom, depth + 1) != cell_id


@st.composite
def cells(draw: st.DrawFn) -> Cell:
    box = draw(micro_boxes(min_side_u=2))
    return build_cell(box, draw(st.integers(10, 18)), draw(st.integers(0, 7)), None)


@given(cells())
def test_split_covers_parent(cell: Cell) -> None:
    children = PLANNER.split(cell)
    parent = MicroBox.of(cell.bbox)
    boxes = [MicroBox.of(c.bbox) for c in children]
    assert len(children) == 4
    assert sum(micro_area(b) for b in boxes) == micro_area(parent)
    sw, se, nw, ne = boxes
    assert (sw.min_lat, sw.min_lng) == (parent.min_lat, parent.min_lng)
    assert (se.min_lat, se.max_lng) == (parent.min_lat, parent.max_lng)
    assert (nw.max_lat, nw.min_lng) == (parent.max_lat, parent.min_lng)
    assert (ne.max_lat, ne.max_lng) == (parent.max_lat, parent.max_lng)
    assert sw.max_lng == se.min_lng == nw.max_lng == ne.min_lng
    assert sw.max_lat == nw.min_lat == se.max_lat == ne.min_lat
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            overlap_lat = min(a.max_lat, b.max_lat) - max(a.min_lat, b.min_lat)
            overlap_lng = min(a.max_lng, b.max_lng) - max(a.min_lng, b.min_lng)
            assert overlap_lat <= 0 or overlap_lng <= 0
    for child in children:
        assert child.zoom == min(cell.zoom + 1, 18)
        assert child.depth == cell.depth + 1
        assert child.parent_id == cell.id
        assert child.center == child.bbox.center()
        assert child.id == make_cell_id(child.bbox, child.zoom, child.depth)


@given(areas(max_side_u=1_000_000), st.integers(1, 60))
@settings(deadline=None)
def test_split_matches_zoom_table(area: object, max_cells: int) -> None:
    from leadatlas.domain import GeoArea  # noqa: PLC0415 - narrow the drawn type

    assert isinstance(area, GeoArea)
    for cell in PLANNER.initial_cells(area, GridOptions(max_cells=max_cells)):
        parent_side = cell_side_km(MicroBox.of(cell.bbox))
        # Skip cells at the zoom cap, cells wider than twice the widest band (their children
        # stay at zoom 10 by the table), and cells across a band edge from cell (0, 0), on which
        # the grid zoom was measured.
        if cell.zoom >= 18 or parent_side > 80 or zoom_for_side_km(parent_side) != cell.zoom:
            continue
        for child in PLANNER.split(cell):
            side = cell_side_km(MicroBox.of(child.bbox))
            if cell_side_ok(side):
                assert child.zoom == zoom_for_side_km(side)


def test_split_ids_deterministic() -> None:
    parent = build_cell(MicroBox(23_700_000, 90_330_000, 23_766_666, 90_390_000), 13, 0, None)
    assert parent.id == "c88b83246a27ed34f259"
    children = PLANNER.split(parent)
    assert [c.id for c in children] == [
        "5c8f207270caef185939",
        "84c6706c7ce711cf5ceb",
        "819bf2fcb28abbf423cd",
        "577fbc8fdb594246e365",
    ]
    assert MicroBox.of(children[0].bbox) == MicroBox(23_700_000, 90_330_000, 23_733_333, 90_360_000)
    assert PLANNER.split(parent) == children


def test_split_at_zoom_cap_keeps_zoom_18() -> None:
    cell = build_cell(MicroBox(0, 0, 10_000, 10_000), 18, 3, None)
    assert {c.zoom for c in PLANNER.split(cell)} == {18}


def test_split_rejects_cells_narrower_than_two_micro_degrees() -> None:
    cell = build_cell(MicroBox(0, 0, 1, 1_000), 18, 0, None)
    with pytest.raises(InvalidInput, match="too small"):
        PLANNER.split(cell)


def _square(side_m: float, depth: int) -> Cell:
    deg = side_m / 1000 / KM_PER_DEG_LAT
    box = MicroBox(0, 0, to_micro(deg), to_micro(deg))
    return Cell(
        id=CellId("x"), bbox=box.to_bbox(), center=box.to_bbox().center(), zoom=14, depth=depth
    )


def test_can_split_rules() -> None:
    options = GridOptions(max_depth=4)
    assert PLANNER.can_split(_square(1_000, 0), options)
    assert PLANNER.can_split(_square(1_000, 3), options)
    assert not PLANNER.can_split(_square(1_000, 4), options)
    assert not PLANNER.can_split(_square(399, 0), options)
    assert PLANNER.can_split(_square(401, 0), options)
    assert not PLANNER.can_split(_square(1_000, 0), GridOptions(max_depth=0))
    strict = QuadGridPlanner(CoverageSettings(coverage_min_cell_m=600), lambda: False)
    assert not strict.can_split(_square(1_000, 0), options)


def test_can_split_uses_the_shorter_side() -> None:
    box = MicroBox(0, 0, to_micro(0.3 / KM_PER_DEG_LAT), to_micro(5 / KM_PER_DEG_LAT))
    cell = build_cell(box, 14, 0, None)
    assert not PLANNER.can_split(cell, GridOptions())
