import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import TypeAdapter, ValidationError

from leadatlas.domain import BBox, BBoxLocation, Cell, CityLocation, GeoPoint, RadiusLocation
from leadatlas.domain.models import LocationSpec
from tests.fakes.factories import make_area, make_bbox, make_cell

lats = st.floats(min_value=-90, max_value=90, allow_nan=False)
lngs = st.floats(min_value=-180, max_value=180, allow_nan=False)


@st.composite
def bboxes(draw: st.DrawFn) -> BBox:
    lat_a, lat_b = draw(lats), draw(lats)
    lng_a, lng_b = draw(lngs), draw(lngs)
    if lat_a == lat_b or lng_a == lng_b:
        lat_a, lat_b, lng_a, lng_b = 0.0, 1.0, 0.0, 1.0
    return BBox(
        min_lat=min(lat_a, lat_b),
        max_lat=max(lat_a, lat_b),
        min_lng=min(lng_a, lng_b),
        max_lng=max(lng_a, lng_b),
    )


@given(lats, lngs)
def test_geopoint_accepts_every_valid_coordinate(lat: float, lng: float) -> None:
    point = GeoPoint(lat=lat, lng=lng)
    assert (point.lat, point.lng) == (lat, lng)


@pytest.mark.parametrize(
    ("lat", "lng"), [(90.0001, 0), (-90.0001, 0), (0, 180.0001), (0, -180.0001), (float("nan"), 0)]
)
def test_geopoint_rejects_out_of_range(lat: float, lng: float) -> None:
    with pytest.raises(ValidationError):
        GeoPoint(lat=lat, lng=lng)


@given(bboxes())
def test_bbox_contains_its_center_and_corners(box: BBox) -> None:
    assert box.contains(box.center())
    assert box.contains(GeoPoint(lat=box.min_lat, lng=box.min_lng))
    assert box.contains(GeoPoint(lat=box.max_lat, lng=box.max_lng))


@given(bboxes(), lats, lngs)
def test_bbox_contains_matches_inclusive_bounds(box: BBox, lat: float, lng: float) -> None:
    expected = box.min_lat <= lat <= box.max_lat and box.min_lng <= lng <= box.max_lng
    assert box.contains(GeoPoint(lat=lat, lng=lng)) is expected


def test_bbox_center_is_midpoint() -> None:
    box = BBox(min_lat=10, min_lng=20, max_lat=12, max_lng=30)
    assert box.center() == GeoPoint(lat=11, lng=25)
    assert not box.contains(GeoPoint(lat=12.0001, lng=25))


@pytest.mark.parametrize(
    "override",
    [
        {"min_lat": 23.90},
        {"min_lat": 24.0},
        {"min_lng": 90.50},
        {"min_lng": 91.0},
        {"max_lat": 91.0},
    ],
)
def test_bbox_rejects_min_not_below_max(override: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        make_bbox(**override)


@pytest.mark.parametrize(("zoom", "depth"), [(0, 0), (22, 0), (14, -1)])
def test_cell_rejects_bad_zoom_or_depth(zoom: int, depth: int) -> None:
    with pytest.raises(ValidationError):
        make_cell(zoom=zoom, depth=depth)


def test_cell_accepts_bounds() -> None:
    assert make_cell(zoom=1).zoom == 1
    assert make_cell(zoom=21, depth=3, parent_id="p").parent_id == "p"
    assert isinstance(make_cell(), Cell)


def test_geo_area_country_code_must_be_upper_alpha2() -> None:
    assert make_area(country_code=None).country_code is None
    for bad in ("bd", "BGD", "B"):
        with pytest.raises(ValidationError):
            make_area(country_code=bad)


def test_location_spec_discriminates_on_kind() -> None:
    adapter: TypeAdapter[LocationSpec] = TypeAdapter(LocationSpec)
    city = adapter.validate_python({"kind": "city", "name": "Dhaka"})
    radius = adapter.validate_python(
        {"kind": "radius", "center": {"lat": 1, "lng": 2}, "radius_m": 500}
    )
    box = adapter.validate_json(
        '{"kind": "bbox", "bbox": {"min_lat": 0, "min_lng": 0, "max_lat": 1, "max_lng": 1}}'
    )
    assert isinstance(city, CityLocation)
    assert city.country_code is None
    assert isinstance(radius, RadiusLocation)
    assert isinstance(box, BBoxLocation)
    with pytest.raises(ValidationError):
        adapter.validate_python({"kind": "polygon"})


def test_city_location_rejects_empty_name() -> None:
    with pytest.raises(ValidationError):
        CityLocation(name="")


@pytest.mark.parametrize("radius", [100, 200_000])
def test_radius_bounds_accepted(radius: int) -> None:
    assert RadiusLocation(center=GeoPoint(lat=0, lng=0), radius_m=radius).radius_m == radius


@pytest.mark.parametrize("radius", [99, 200_001])
def test_radius_bounds_rejected(radius: int) -> None:
    with pytest.raises(ValidationError):
        RadiusLocation(center=GeoPoint(lat=0, lng=0), radius_m=radius)


def test_models_are_frozen_and_reject_extra_fields() -> None:
    point = GeoPoint(lat=1, lng=2)
    with pytest.raises(ValidationError):
        point.lat = 3  # type: ignore[misc]  # assigning to a frozen field is the point here
    with pytest.raises(ValidationError):
        GeoPoint.model_validate({"lat": 1, "lng": 2, "alt": 3})


def test_geo_area_radius() -> None:
    assert make_area().radius_m is None
    assert make_area(radius_m=100).radius_m == 100
    for bad in (99, 200_001):
        with pytest.raises(ValidationError):
            make_area(radius_m=bad)
