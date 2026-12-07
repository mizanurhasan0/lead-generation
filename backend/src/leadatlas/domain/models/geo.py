"""Geography value objects and the location input union (01-contracts.md section 3.1)."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from leadatlas.domain.base import CountryCode, DomainModel, NonEmptyStr
from leadatlas.domain.ids import CellId

Latitude = Annotated[float, Field(ge=-90.0, le=90.0, allow_inf_nan=False)]
Longitude = Annotated[float, Field(ge=-180.0, le=180.0, allow_inf_nan=False)]

MIN_ZOOM = 1
MAX_ZOOM = 21
MIN_RADIUS_M = 100
MAX_RADIUS_M = 200_000


class GeoPoint(DomainModel):
    """A WGS84 coordinate; latitude in -90..90 and longitude in -180..180 degrees."""

    lat: Latitude
    lng: Longitude


class BBox(DomainModel):
    """An axis-aligned bounding box with ``min < max`` on both axes.

    Boxes crossing the antimeridian are not representable.
    """

    min_lat: Latitude
    min_lng: Longitude
    max_lat: Latitude
    max_lng: Longitude

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.min_lat >= self.max_lat:
            msg = f"min_lat ({self.min_lat}) must be less than max_lat ({self.max_lat})"
            raise ValueError(msg)
        if self.min_lng >= self.max_lng:
            msg = f"min_lng ({self.min_lng}) must be less than max_lng ({self.max_lng})"
            raise ValueError(msg)
        return self

    def contains(self, p: GeoPoint) -> bool:
        """Return whether ``p`` lies inside the box; points on an edge are inside."""
        return self.min_lat <= p.lat <= self.max_lat and self.min_lng <= p.lng <= self.max_lng

    def center(self) -> GeoPoint:
        """Return the midpoint of the box in degree space."""
        return GeoPoint(
            lat=(self.min_lat + self.max_lat) / 2,
            lng=(self.min_lng + self.max_lng) / 2,
        )


class Cell(DomainModel):
    """One rectangular search area of the adaptive grid."""

    id: CellId
    bbox: BBox
    center: GeoPoint
    zoom: int = Field(ge=MIN_ZOOM, le=MAX_ZOOM)
    depth: int = Field(ge=0, description="0 for cells of the initial grid")
    parent_id: CellId | None = None


class GeoArea(DomainModel):
    """A resolved search area."""

    name: str
    center: GeoPoint
    bbox: BBox
    country_code: CountryCode | None = None
    radius_m: int | None = Field(
        default=None, ge=MIN_RADIUS_M, le=MAX_RADIUS_M, description="set only for radius locations"
    )
    source: str = Field(description='"nominatim", "literal" or "cache"')


class CityLocation(DomainModel):
    """A named place to be geocoded, optionally restricted to one country."""

    kind: Literal["city"] = "city"
    name: NonEmptyStr
    country_code: CountryCode | None = None


class RadiusLocation(DomainModel):
    """A circle around a point; the radius is 100 m to 200 km."""

    kind: Literal["radius"] = "radius"
    center: GeoPoint
    radius_m: int = Field(ge=MIN_RADIUS_M, le=MAX_RADIUS_M)


class BBoxLocation(DomainModel):
    """A literal bounding box."""

    kind: Literal["bbox"] = "bbox"
    bbox: BBox


LocationSpec = Annotated[CityLocation | RadiusLocation | BBoxLocation, Field(discriminator="kind")]
"""Location input of a job, discriminated on ``kind``."""
