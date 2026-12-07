"""Distance, box metrics and radius boxes (03 A0, A1.1, A6)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from leadatlas.coverage.geo import (
    POLAR_OR_ANTIMERIDIAN,
    MicroBox,
    area_km2,
    bbox_from_radius,
    cell_intersects_circle,
    from_micro,
    haversine_m,
    height_km,
    to_micro,
    width_km,
)
from leadatlas.domain import BBox, GeoPoint, InvalidInput
from tests.unit.coverage.strategies import destination

VECTORS = [
    ((23.8103, 90.4125), (23.8103, 90.4125), 0.0),
    ((0, 0), (0, 1), 111_195.08),
    ((0, 0), (90, 0), 10_007_557.22),
    ((23.8103, 90.4125), (22.3569, 91.7832), 213_952.49),
    ((51.5074, -0.1278), (48.8566, 2.3522), 343_556.54),
    ((0, 179.5), (0, -179.5), 111_195.08),
    ((23.8103, 90.4125), (23.8113, 90.4125), 111.20),
]

points = st.builds(
    GeoPoint,
    lat=st.floats(-90, 90, allow_nan=False),
    lng=st.floats(-180, 180, allow_nan=False),
)


@pytest.mark.parametrize(("a", "b", "expected"), VECTORS)
def test_haversine_vectors(a: tuple[float, float], b: tuple[float, float], expected: float) -> None:
    pa, pb = GeoPoint(lat=a[0], lng=a[1]), GeoPoint(lat=b[0], lng=b[1])
    assert haversine_m(pa, pb) == pytest.approx(expected, abs=0.5)


@given(points, points, points)
def test_haversine_properties(a: GeoPoint, b: GeoPoint, c: GeoPoint) -> None:
    ab, ba = haversine_m(a, b), haversine_m(b, a)
    assert ab == ba
    assert ab >= 0.0
    assert haversine_m(a, a) == 0.0
    assert haversine_m(a, c) <= (ab + haversine_m(b, c)) * (1 + 1e-6) + 1e-6


@given(
    st.floats(-80, 80),
    st.floats(-170, 170),
    st.integers(100, 200_000),
    st.floats(0.0, 1.0),
    st.floats(0.0, 360.0),
)
def test_radius_bbox_contains_circle(
    lat: float, lng: float, radius: int, share: float, bearing: float
) -> None:
    center = GeoPoint(lat=lat, lng=lng)
    try:
        bbox = bbox_from_radius(center, radius)
    except InvalidInput:
        return  # the box would pass the polar limit or the antimeridian: rejected, not shrunk
    for i in range(16):
        assert bbox.contains(destination(center, i * 22.5, radius))
    point = destination(center, bearing, radius * share)
    assert haversine_m(center, point) <= radius * (1 + 1e-9)
    assert bbox.contains(point)


def test_radius_bbox_example() -> None:
    box = MicroBox.of(bbox_from_radius(GeoPoint(lat=23.8103, lng=90.4125), 5_000))
    assert box == MicroBox(23_765_109, 90_363_088, 23_855_491, 90_461_912)


def test_radius_bbox_rejects_polar_and_antimeridian_spill() -> None:
    with pytest.raises(InvalidInput, match=POLAR_OR_ANTIMERIDIAN):
        bbox_from_radius(GeoPoint(lat=84.9, lng=0), 50_000)
    with pytest.raises(InvalidInput, match=POLAR_OR_ANTIMERIDIAN):
        bbox_from_radius(GeoPoint(lat=0, lng=179.9), 50_000)


def test_micro_degrees_round_half_up() -> None:
    assert to_micro(23.7) == 23_700_000
    assert to_micro(-33.9) == -33_900_000
    assert to_micro(0.0000005) == 1
    assert to_micro(-0.0000005) == 0
    assert from_micro(23_766_666) == 23.766666


def test_bbox_metrics() -> None:
    bbox = BBox(min_lat=23.70, min_lng=90.33, max_lat=23.90, max_lng=90.51)
    assert height_km(bbox) == pytest.approx(22.264)
    assert width_km(bbox) == pytest.approx(18.334, abs=1e-3)
    assert area_km2(bbox) == pytest.approx(22.264 * 18.334, rel=1e-4)


def test_width_uses_clamped_cosine_near_the_pole() -> None:
    bbox = BBox(min_lat=89.99, min_lng=0.0, max_lat=90.0, max_lng=1.0)
    assert width_km(bbox) == pytest.approx(111.32 * 0.01)


def test_cell_intersects_circle_keeps_the_centre_cell_and_drops_far_cells() -> None:
    center = GeoPoint(lat=10.0, lng=10.0)
    assert cell_intersects_circle(
        BBox(min_lat=9.9, min_lng=9.9, max_lat=10.1, max_lng=10.1), center, 100
    )
    assert not cell_intersects_circle(
        BBox(min_lat=11.0, min_lng=11.0, max_lat=11.1, max_lng=11.1), center, 1_000
    )
