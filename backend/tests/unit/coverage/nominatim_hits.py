"""Hand-written Nominatim search hits for the geocoder tests (no real responses are stored)."""

Raw = dict[str, object]


def raw_hit(  # noqa: PLR0913 - one keyword per Nominatim field keeps fixtures readable
    *,
    addresstype: str | None = "city",
    importance: float | None = 0.5,
    osm_type: str = "relation",
    country: str = "bd",
    box: list[str] | None = None,
    lat: str = "23.8103",
    lon: str = "90.4125",
    name: str = "Dhaka, Bangladesh",
    category: str = "place",
    type_: str = "city",
) -> Raw:
    hit: Raw = {
        "lat": lat,
        "lon": lon,
        "boundingbox": box or ["23.6", "24.0", "90.2", "90.6"],
        "category": category,
        "type": type_,
        "osm_type": osm_type,
        "display_name": name,
        "address": {"country_code": country},
    }
    if addresstype is not None:
        hit["addresstype"] = addresstype
    if importance is not None:
        hit["importance"] = importance
    return hit
