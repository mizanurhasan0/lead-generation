"""Nominatim response parsing and hit selection (03 A1.2, A1.3)."""

import pytest

from leadatlas.coverage.nominatim import (
    NominatimHit,
    area_from_hit,
    cache_key,
    choose_hit,
    clean_query,
    parse_hits,
    search_params,
    tier_of,
    user_agent,
)
from leadatlas.domain import GeocoderUnavailable, InvalidInput, LocationNotFound
from tests.unit.coverage.nominatim_hits import Raw, raw_hit


def hits(*raws: Raw) -> tuple[NominatimHit, ...]:
    return parse_hits(list(raws))


def test_choose_hit_tiers() -> None:
    settlement = raw_hit(addresstype="town", importance=0.1, name="town")
    region = raw_hit(addresstype="state", importance=0.9, name="region")
    country = raw_hit(addresstype="country", importance=1.0, name="country")
    assert choose_hit(hits(country, region, settlement), None).display_name == "town"
    assert choose_hit(hits(country, region), None).display_name == "region"
    assert choose_hit(hits(country), None).display_name == "country"


def test_choose_hit_poi_only_raises_with_hint() -> None:
    poi = raw_hit(addresstype="amenity", name="cafe")
    with pytest.raises(LocationNotFound, match="points of interest; use a radius search"):
        choose_hit(hits(poi), "BD", name="Cafe X")
    with pytest.raises(LocationNotFound, match=r"^No place found for 'Cafe X' in BD: "):
        choose_hit(hits(poi), "BD", name="Cafe X")


def test_choose_hit_country_filter() -> None:
    india = raw_hit(country="in", importance=0.9, name="india")
    bangladesh = raw_hit(country="bd", importance=0.1, name="bangladesh")
    assert choose_hit(hits(india, bangladesh), "BD").display_name == "bangladesh"
    with pytest.raises(LocationNotFound, match=r"^No place found for 'Dhaka' in BD$"):
        choose_hit(hits(india), "BD", name="Dhaka")


def test_choose_hit_relation_beats_node_on_equal_importance() -> None:
    node = raw_hit(osm_type="node", name="node")
    relation = raw_hit(osm_type="relation", name="relation")
    way = raw_hit(osm_type="way", name="way")
    assert choose_hit(hits(node, relation), None).display_name == "relation"
    assert choose_hit(hits(node, way, relation), None).display_name == "way"
    assert choose_hit(hits(node, raw_hit(osm_type="node", name="n2")), None).display_name == "node"


def test_choose_hit_importance_wins_and_missing_counts_as_zero() -> None:
    low = raw_hit(importance=0.2, name="low")
    missing = raw_hit(importance=None, name="missing")
    high = raw_hit(importance=0.7, osm_type="node", name="high")
    assert choose_hit(hits(missing, low, high), None).display_name == "high"
    assert choose_hit(hits(missing, low), None).display_name == "low"


def test_choose_hit_drops_broken_and_antimeridian_boxes() -> None:
    inverted = raw_hit(box=["24.0", "23.6", "90.2", "90.6"], importance=0.9, name="inverted")
    crossing = raw_hit(box=["-17", "-16", "179", "-179"], importance=0.9, name="crossing")
    garbage = raw_hit(box=["a", "b", "c", "d"], importance=0.9, name="garbage")
    bad_lat = raw_hit(lat="north", importance=0.9, name="bad_lat")
    good = raw_hit(importance=0.1, name="good")
    assert choose_hit(hits(inverted, crossing, garbage, bad_lat, good), None).display_name == "good"
    with pytest.raises(LocationNotFound):
        choose_hit(hits(inverted, crossing), None)


def test_tier_fallbacks() -> None:
    boundary = hits(raw_hit(addresstype=None, category="boundary", type_="administrative"))[0]
    by_type = hits(raw_hit(addresstype=None, category="place", type_="village"))[0]
    unknown = hits(raw_hit(addresstype=None, category="shop", type_="bakery"))[0]
    assert tier_of(boundary) == 1
    assert tier_of(by_type) == 0
    assert tier_of(unknown) is None


def test_parse_hits_rejects_non_list_and_skips_non_objects() -> None:
    with pytest.raises(GeocoderUnavailable):
        parse_hits({"error": "x"})
    parsed = parse_hits([raw_hit(), "junk", 3, {"lat": True, "boundingbox": [1, 2, 3]}])
    assert len(parsed) == 2
    assert parsed[1].lat is None
    assert parsed[1].box is None


def test_area_from_hit_uses_settlement_point_and_country() -> None:
    hit = choose_hit(hits(raw_hit()), None)
    area = area_from_hit(hit, "Dhaka", None)
    assert (area.center.lat, area.center.lng) == (23.8103, 90.4125)
    assert area.country_code == "BD"
    assert area.source == "nominatim"
    assert area.name == "Dhaka, Bangladesh"


def test_area_from_hit_falls_back_to_box_centre_and_requested_country() -> None:
    hit = choose_hit(hits(raw_hit(lat="10.0", lon="10.0", country="")), None)
    area = area_from_hit(hit, "Dhaka", "BD")
    assert area.center == area.bbox.center()
    assert area.country_code == "BD"
    assert area_from_hit(hit, "Dhaka", None).country_code is None


def test_area_from_hit_expands_small_boxes_to_one_km() -> None:
    tiny = raw_hit(box=["23.8100", "23.8101", "90.4120", "90.4121"], lat="23.81005", lon="90.41205")
    area = area_from_hit(choose_hit(hits(tiny), None), "Tiny", None)
    from leadatlas.coverage.geo import height_km, width_km  # noqa: PLC0415

    assert height_km(area.bbox) == pytest.approx(1.0)
    assert width_km(area.bbox) == pytest.approx(1.0)
    assert area.bbox.center().lat == pytest.approx(23.81005)


def test_area_from_hit_truncates_long_names() -> None:
    hit = choose_hit(hits(raw_hit(name="x" * 300)), None)
    assert len(area_from_hit(hit, "q", None).name) == 200


def test_area_from_hit_needs_coordinates() -> None:
    broken = parse_hits([{"lat": "1"}])[0]
    with pytest.raises(ValueError, match="coordinates"):
        area_from_hit(broken, "q", None)


def test_query_cleaning() -> None:
    assert clean_query("  New   York \t City ") == "New York City"
    with pytest.raises(InvalidInput):
        clean_query(" x ")
    with pytest.raises(InvalidInput):
        clean_query("x" * 121)


def test_cache_key_normalisation() -> None:
    assert cache_key("Dhaka", "BD") == "city|v1|dhaka|BD"
    assert cache_key("  Dhaka ,BD ", None) == cache_key("dhaka,bd", None)
    full_width = "\uff24\uff28\uff21\uff2b\uff21"  # "DHAKA" in full-width letters
    assert cache_key(full_width, None) == cache_key("dhaka", None) == "city|v1|dhaka|"
    assert cache_key("Straße", None) == cache_key("STRASSE", None)


def test_params_and_user_agent() -> None:
    assert search_params("Dhaka", None)["format"] == "jsonv2"
    assert "countrycodes" not in search_params("Dhaka", None)
    assert search_params("Dhaka", "BD")["countrycodes"] == "bd"
    assert user_agent("LeadAtlas/1", None) == "LeadAtlas/1"
    assert user_agent("LeadAtlas/1", "me@example.com") == "LeadAtlas/1 (me@example.com)"
