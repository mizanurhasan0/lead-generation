"""Coverage: geocoding, the adaptive search grid, clipping and distance (03-coverage-scoring.md).

Only ``geocoder`` performs I/O; everything else is pure and synchronous.
"""

from leadatlas.coverage.area import distance_from_center_m, is_in_area
from leadatlas.coverage.cache import InMemoryGeocodeCache
from leadatlas.coverage.cell_id import make_cell_id
from leadatlas.coverage.config import CoverageSettings
from leadatlas.coverage.geo import EARTH_RADIUS_M, haversine_m
from leadatlas.coverage.geocoder import NominatimGeocoder
from leadatlas.coverage.grid import QuadGridPlanner

__all__ = [
    "EARTH_RADIUS_M",
    "CoverageSettings",
    "InMemoryGeocodeCache",
    "NominatimGeocoder",
    "QuadGridPlanner",
    "distance_from_center_m",
    "haversine_m",
    "is_in_area",
    "make_cell_id",
]
