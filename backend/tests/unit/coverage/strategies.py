"""Hypothesis strategies and helpers shared by the coverage tests."""

import math

from hypothesis import strategies as st

from leadatlas.coverage import CoverageSettings, QuadGridPlanner
from leadatlas.coverage.geo import MICRO, MicroBox
from leadatlas.domain import BBox, GeoArea, GeoPoint

PLANNER = QuadGridPlanner(CoverageSettings(), lambda: False)


def area_of(bbox: BBox, *, radius_m: int | None = None, center: GeoPoint | None = None) -> GeoArea:
    """Return a literal area over ``bbox``."""
    return GeoArea(
        name="test",
        center=center or bbox.center(),
        bbox=bbox,
        radius_m=radius_m,
        source="literal",
    )


def micro_area(box: MicroBox) -> int:
    """Return the area of ``box`` in square micro-degrees."""
    return (box.max_lat - box.min_lat) * (box.max_lng - box.min_lng)


@st.composite
def micro_boxes(
    draw: st.DrawFn, *, min_side_u: int = 2, max_side_u: int = 3 * MICRO, max_abs_lat: int = 60
) -> MicroBox:
    """Draw a box in micro-degrees with sides between ``min_side_u`` and ``max_side_u``."""
    min_lat = draw(st.integers(-max_abs_lat * MICRO, max_abs_lat * MICRO - max_side_u))
    min_lng = draw(st.integers(-170 * MICRO, 170 * MICRO - max_side_u))
    height = draw(st.integers(min_side_u, max_side_u))
    width = draw(st.integers(min_side_u, max_side_u))
    return MicroBox(min_lat, min_lng, min_lat + height, min_lng + width)


@st.composite
def areas(draw: st.DrawFn, *, max_side_u: int = 3 * MICRO) -> GeoArea:
    """Draw a city-like area at least about 100 m on each side."""
    box = draw(micro_boxes(min_side_u=1_000, max_side_u=max_side_u))
    return area_of(box.to_bbox())


def cell_side_ok(side_km: float, margin: float = 0.02) -> bool:
    """Return whether ``side_km`` is not within ``margin`` (relative) of a zoom band edge."""
    edges = [0.3125 * 2**i for i in range(8)]
    return all(abs(side_km - e) > margin * e for e in edges)


def destination(center: GeoPoint, bearing_deg: float, distance_m: float) -> GeoPoint:
    """Return the point ``distance_m`` from ``center`` along ``bearing_deg`` on the sphere."""
    radius = 6_371_008.8
    delta = distance_m / radius
    theta = math.radians(bearing_deg)
    phi1, lam1 = math.radians(center.lat), math.radians(center.lng)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    )
    lam2 = lam1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    return GeoPoint(lat=math.degrees(phi2), lng=math.degrees(lam2))
