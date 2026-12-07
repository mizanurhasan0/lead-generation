"""Distance from the area centre and the in-area clip (03-coverage-scoring.md A5).

Results are clipped against the area, never against the cell that found them: Google ignores
the viewport, and dedup turns repeats into one business.
"""

from leadatlas.coverage.geo import haversine_m
from leadatlas.domain import GeoArea, GeoPoint


def distance_from_center_m(area: GeoArea, point: GeoPoint | None) -> float | None:
    """Return the distance from the area centre in metres, or ``None`` for an unknown point."""
    if point is None:
        return None
    return haversine_m(area.center, point)


def is_in_area(area: GeoArea, point: GeoPoint | None, *, strict_clip: bool) -> bool:
    """Return whether ``point`` lies in the searched area.

    An unknown point cannot be proven outside and counts as inside, and so does every point when
    ``strict_clip`` is off. Radius areas compare the distance with ``radius_m`` (inclusive);
    other areas test the area box (inclusive edges).
    """
    if point is None or not strict_clip:
        return True
    if area.radius_m is not None:
        return haversine_m(area.center, point) <= area.radius_m
    return area.bbox.contains(point)
