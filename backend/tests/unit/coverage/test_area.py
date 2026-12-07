"""Radius cells and the in-area clip (03 A5)."""

import math

import pytest

from leadatlas.coverage import distance_from_center_m, is_in_area
from leadatlas.coverage.geo import (
    MicroBox,
    bbox_from_radius,
    cell_intersects_circle,
    height_km,
    width_km,
)
from leadatlas.coverage.tiling import split_edges
from leadatlas.domain import BBox, GeoPoint, GridOptions
from tests.unit.coverage.strategies import PLANNER, area_of, destination

CENTER = GeoPoint(lat=23.8103, lng=90.4125)
RADIUS_AREA = area_of(bbox_from_radius(CENTER, 10_000), radius_m=10_000, center=CENTER)
BOX_AREA = area_of(BBox(min_lat=23.70, min_lng=90.33, max_lat=23.90, max_lng=90.51))


def test_radius_drops_outside_cells() -> None:
    cells = PLANNER.initial_cells(RADIUS_AREA, GridOptions(initial_cell_km=1.0))
    kept = {MicroBox.of(c.bbox) for c in cells}
    outer = MicroBox.of(RADIUS_AREA.bbox)
    # The box is a little over 20 km a side (sphere metres plus a 0.5 % margin), so 1 km
    # cells give a grid of ceil(side) rows and columns.
    rows = math.ceil(height_km(RADIUS_AREA.bbox) - 1e-9)
    cols = math.ceil(width_km(RADIUS_AREA.bbox) - 1e-9)
    lat_edges = split_edges(outer.min_lat, outer.max_lat, rows)
    lng_edges = split_edges(outer.min_lng, outer.max_lng, cols)
    full = [
        MicroBox(lat_edges[r], lng_edges[c], lat_edges[r + 1], lng_edges[c + 1])
        for r in range(rows)
        for c in range(cols)
    ]
    assert kept <= set(full)
    for corner in (full[0], full[cols - 1], full[-cols], full[-1]):
        assert corner not in kept
    assert any(c.bbox.contains(CENTER) for c in cells)
    for box in full:
        assert (box in kept) == cell_intersects_circle(box.to_bbox(), CENTER, 10_000)
    assert len(cells) < len(full)


def test_radius_area_containing_center_cell_is_kept_with_tiny_radius() -> None:
    area = area_of(bbox_from_radius(CENTER, 100), radius_m=100, center=CENTER)
    cells = PLANNER.initial_cells(area, GridOptions(initial_cell_km=0.2))
    assert any(c.bbox.contains(CENTER) for c in cells)


def test_distance_from_center() -> None:
    point = GeoPoint(lat=23.8113, lng=90.4125)
    area = area_of(BOX_AREA.bbox, center=CENTER)
    assert distance_from_center_m(area, point) == pytest.approx(111.20, abs=0.5)
    assert distance_from_center_m(area, None) is None


def test_is_in_area_table() -> None:
    far = GeoPoint(lat=40.0, lng=-70.0)
    assert is_in_area(RADIUS_AREA, None, strict_clip=True)
    assert is_in_area(BOX_AREA, None, strict_clip=True)
    assert is_in_area(RADIUS_AREA, far, strict_clip=False)
    assert is_in_area(BOX_AREA, far, strict_clip=False)
    # radius: by distance, not by box; a box corner is outside the circle
    assert is_in_area(RADIUS_AREA, destination(CENTER, 45.0, 9_999), strict_clip=True)
    assert not is_in_area(RADIUS_AREA, destination(CENTER, 45.0, 10_050), strict_clip=True)
    corner = GeoPoint(lat=RADIUS_AREA.bbox.max_lat, lng=RADIUS_AREA.bbox.max_lng)
    assert RADIUS_AREA.bbox.contains(corner)
    assert not is_in_area(RADIUS_AREA, corner, strict_clip=True)
    # city or bbox: the area box with inclusive edges
    edge = GeoPoint(lat=23.70, lng=90.51)
    assert is_in_area(BOX_AREA, edge, strict_clip=True)
    assert is_in_area(BOX_AREA, CENTER, strict_clip=True)
    assert not is_in_area(BOX_AREA, GeoPoint(lat=23.6999, lng=90.4), strict_clip=True)


def test_is_in_area_radius_boundary() -> None:
    # No float point lies exactly on an integer radius, so the boundary is pinned from both
    # sides within a micrometre.
    area = area_of(bbox_from_radius(CENTER, 5_000), radius_m=5_000, center=CENTER)
    assert is_in_area(area, destination(CENTER, 0.0, 5_000 - 1e-6), strict_clip=True)
    assert not is_in_area(area, destination(CENTER, 0.0, 5_000 + 1e-6), strict_clip=True)
