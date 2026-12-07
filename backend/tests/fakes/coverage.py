"""Fake geocoder."""

import math
from collections.abc import Mapping

from leadatlas.domain import (
    BBox,
    BBoxLocation,
    CityLocation,
    GeoArea,
    LocationNotFound,
    LocationSpec,
    RadiusLocation,
)

METERS_PER_DEGREE_LAT = 111_320.0
"""Mean length of one degree of latitude; precise enough for a test double."""
MIN_COS_LAT = 1e-6


class FakeGeocoder:
    """Resolves cities from a table keyed by case-folded name; boxes and circles literally.

    An unknown city raises ``LocationNotFound``. A ``RadiusLocation`` resolves to the box
    enclosing the circle (equirectangular approximation, clamped to valid coordinates).
    """

    def __init__(self, cities: Mapping[str, GeoArea] | None = None) -> None:
        self._cities = {name.casefold(): area for name, area in (cities or {}).items()}
        self.calls: list[LocationSpec] = []

    async def resolve(self, location: LocationSpec) -> GeoArea:
        """Resolve ``location`` to an area."""
        self.calls.append(location)
        match location:
            case CityLocation():
                area = self._cities.get(location.name.casefold())
                if area is None:
                    msg = f"no area for {location.name!r}"
                    raise LocationNotFound(msg)
                return area
            case BBoxLocation():
                return _literal("bbox", location.bbox)
            case RadiusLocation():
                return _literal("radius", _circle_bbox(location))


def _literal(name: str, bbox: BBox) -> GeoArea:
    return GeoArea(name=name, center=bbox.center(), bbox=bbox, country_code=None, source="literal")


def _circle_bbox(location: RadiusLocation) -> BBox:
    lat, lng = location.center.lat, location.center.lng
    d_lat = location.radius_m / METERS_PER_DEGREE_LAT
    d_lng = d_lat / max(math.cos(math.radians(lat)), MIN_COS_LAT)
    return BBox(
        min_lat=max(lat - d_lat, -90.0),
        min_lng=max(lng - d_lng, -180.0),
        max_lat=min(lat + d_lat, 90.0),
        max_lng=min(lng + d_lng, 180.0),
    )
