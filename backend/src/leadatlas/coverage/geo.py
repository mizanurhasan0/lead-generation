"""Geometry helpers: constants, micro-degrees, great-circle distance and box metrics.

Everything here is pure. Cell edges are integers in micro-degrees (µ°) so that tiling is exact
and cell ids never depend on float formatting (03-coverage-scoring.md A0).
"""

import math
from dataclasses import dataclass

from leadatlas.domain import BBox, GeoPoint, InvalidInput

EARTH_RADIUS_M = 6_371_008.8
"""IUGG mean Earth radius in metres."""
KM_PER_DEG_LAT = 111.32
"""Kilometres per degree of latitude."""
M_PER_DEG_LAT = KM_PER_DEG_LAT * 1000
MICRO = 1_000_000
"""Micro-degrees per degree."""
MAX_ABS_LAT = 85.0
"""Web-Mercator limit; areas reaching beyond it are rejected."""
MAX_ABS_LNG = 180.0
ZOOM_MIN = 10
ZOOM_MAX = 18
MIN_COS_LAT = 0.01
"""Floor for the longitude scale so boxes near the poles keep a finite width."""
CIRCLE_TOLERANCE = 1.005
"""Relative slack of the cell-versus-circle test: keep a cell rather than drop it."""
CIRCLE_TOLERANCE_M = 1.0
M_PER_DEG_SPHERE = EARTH_RADIUS_M * math.pi / 180
"""Metres per degree of latitude on the sphere ``haversine_m`` uses (about 111 195 m)."""
RADIUS_BOX_MARGIN = 1.005
"""Outward margin of a radius box, so micro-degree snapping never cuts into the circle."""

POLAR_OR_ANTIMERIDIAN = "area crosses the polar limit or the antimeridian"


def to_micro(x: float) -> int:
    """Return ``x`` degrees as whole micro-degrees, rounding half up."""
    return math.floor(x * MICRO + 0.5)


def from_micro(u: int) -> float:
    """Return micro-degrees ``u`` as degrees."""
    return u / MICRO


@dataclass(frozen=True, slots=True)
class MicroBox:
    """A box with edges in micro-degrees; ``min < max`` on both axes."""

    min_lat: int
    min_lng: int
    max_lat: int
    max_lng: int

    @classmethod
    def of(cls, bbox: BBox) -> "MicroBox":
        """Snap ``bbox`` to micro-degrees."""
        return cls(
            to_micro(bbox.min_lat),
            to_micro(bbox.min_lng),
            to_micro(bbox.max_lat),
            to_micro(bbox.max_lng),
        )

    def to_bbox(self) -> BBox:
        """Return the box in degrees."""
        return BBox(
            min_lat=from_micro(self.min_lat),
            min_lng=from_micro(self.min_lng),
            max_lat=from_micro(self.max_lat),
            max_lng=from_micro(self.max_lng),
        )


def haversine_m(a: GeoPoint, b: GeoPoint) -> float:
    """Return the great-circle distance between ``a`` and ``b`` in metres on a sphere.

    Symmetric, never negative, ``0.0`` for identical points; within about 0.5 % of the
    ellipsoidal distance.
    """
    phi1, lam1 = math.radians(a.lat), math.radians(a.lng)
    phi2, lam2 = math.radians(b.lat), math.radians(b.lng)
    h = (
        math.sin((phi2 - phi1) / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin((lam2 - lam1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def lng_scale(lat: float) -> float:
    """Return the east-west length of one degree relative to one degree of latitude."""
    return max(math.cos(math.radians(lat)), MIN_COS_LAT)


def height_km(bbox: BBox) -> float:
    """Return the north-south extent of ``bbox`` in kilometres."""
    return (bbox.max_lat - bbox.min_lat) * KM_PER_DEG_LAT


def width_km(bbox: BBox) -> float:
    """Return the east-west extent of ``bbox`` in kilometres, measured at its middle latitude."""
    mid_lat = (bbox.min_lat + bbox.max_lat) / 2
    return (bbox.max_lng - bbox.min_lng) * KM_PER_DEG_LAT * lng_scale(mid_lat)


def area_km2(bbox: BBox) -> float:
    """Return the approximate surface of ``bbox`` in square kilometres."""
    return height_km(bbox) * width_km(bbox)


def checked_bbox(min_lat: float, min_lng: float, max_lat: float, max_lng: float) -> BBox:
    """Build a box, rejecting edges beyond ±85° latitude or ±180° longitude.

    Raises ``InvalidInput`` with a user-facing message instead of a validation error.
    """
    beyond_pole = max(abs(min_lat), abs(max_lat)) > MAX_ABS_LAT
    beyond_antimeridian = max(abs(min_lng), abs(max_lng)) > MAX_ABS_LNG
    if beyond_pole or beyond_antimeridian:
        raise InvalidInput(POLAR_OR_ANTIMERIDIAN)
    return BBox(min_lat=min_lat, min_lng=min_lng, max_lat=max_lat, max_lng=max_lng)


def bbox_from_radius(center: GeoPoint, radius_m: float) -> BBox:
    """Return a box containing every point within ``radius_m`` of ``center``.

    Degrees per metre come from the same sphere as ``haversine_m``; longitude is scaled at the
    box edge farthest from the equator (where a degree is shortest), and a 0.5 % margin is
    added before each edge is snapped to micro-degrees. Raises ``InvalidInput`` when the box
    would cross the polar limit or the antimeridian.
    """
    dlat = radius_m / M_PER_DEG_SPHERE * RADIUS_BOX_MARGIN
    farthest_lat = min(abs(center.lat) + dlat, 90.0)
    dlng = radius_m / (M_PER_DEG_SPHERE * lng_scale(farthest_lat)) * RADIUS_BOX_MARGIN
    return checked_bbox(
        from_micro(to_micro(center.lat - dlat)),
        from_micro(to_micro(center.lng - dlng)),
        from_micro(to_micro(center.lat + dlat)),
        from_micro(to_micro(center.lng + dlng)),
    )


def nearest_point(bbox: BBox, point: GeoPoint) -> GeoPoint:
    """Return the point of ``bbox`` closest to ``point`` (coordinates clamped to the box)."""
    return GeoPoint(
        lat=min(max(point.lat, bbox.min_lat), bbox.max_lat),
        lng=min(max(point.lng, bbox.min_lng), bbox.max_lng),
    )


def within_circle_m(distance_m: float, radius_m: float) -> bool:
    """Return whether ``distance_m`` passes the tolerant cell-versus-circle test."""
    return distance_m <= radius_m * CIRCLE_TOLERANCE + CIRCLE_TOLERANCE_M


def cell_intersects_circle(bbox: BBox, center: GeoPoint, radius_m: float) -> bool:
    """Return whether ``bbox`` touches the circle, with a small tolerance in favour of keeping.

    The cell containing the centre is always kept. Cells are never trimmed to the circle.
    """
    return within_circle_m(haversine_m(center, nearest_point(bbox, center)), radius_m)
