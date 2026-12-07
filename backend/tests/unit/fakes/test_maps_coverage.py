import pytest

from leadatlas.domain import (
    BBoxLocation,
    CellId,
    CityLocation,
    CollectMode,
    GeoPoint,
    LocationNotFound,
    RadiusLocation,
)
from tests.fakes import EMPTY_COLLECT_RESULT, FakeDetailEnricher, FakeGeocoder, ScriptedCollector
from tests.fakes.factories import (
    make_area,
    make_bbox,
    make_block,
    make_cell,
    make_collect_result,
    make_place,
    make_query,
)


async def test_collector_returns_scripted_results() -> None:
    single = make_collect_result(make_place(), saturated=True)
    first = make_collect_result(block=make_block())
    second = make_collect_result(make_place("ChIJ2"))
    collector = ScriptedCollector(
        {CellId("a"): single, CellId("b"): [first, second]}, mode=CollectMode.DETAILED
    )
    query_a = make_query(make_cell("a"))
    query_b = make_query(make_cell("b"))
    assert collector.mode is CollectMode.DETAILED
    assert await collector.collect(query_a) == single
    assert await collector.collect(query_a) == single
    assert await collector.collect(query_b) == first
    assert await collector.collect(query_b) == second
    assert await collector.collect(query_b) == second
    assert await collector.collect(make_query(make_cell("z"))) == EMPTY_COLLECT_RESULT
    assert len(collector.queries) == 6


async def test_detail_enricher_fills_only_needed_unknown_fields() -> None:
    place = make_place(website_url="https://old.example/")
    enricher = FakeDetailEnricher(
        {
            "pid:ChIJtest": {
                "phone_raw": "+880 1712-345678",
                "website_url": "https://new.example/",
                "hours": {"monday": ["9-5"]},
                "description": None,
            }
        }
    )
    result = await enricher.enrich(place, frozenset({"phone_raw", "website_url", "description"}))
    assert result.filled == {"phone_raw"}
    assert result.place.phone_raw == "+880 1712-345678"
    assert result.place.website_url == "https://old.example/"
    assert result.place.hours is None
    assert result.block is None
    assert enricher.calls == [(place, frozenset({"phone_raw", "website_url", "description"}))]


async def test_detail_enricher_nothing_found_or_blocked() -> None:
    place = make_place()
    assert (await FakeDetailEnricher().enrich(place, frozenset({"hours"}))).place is place
    no_ids = make_place(place_id=None)
    assert (await FakeDetailEnricher().enrich(no_ids, frozenset({"hours"}))).filled == set()
    block = make_block()
    blocked = await FakeDetailEnricher({"pid:ChIJtest": {"phone_raw": "1"}}, block=block).enrich(
        place, frozenset({"phone_raw"})
    )
    assert blocked.place is place
    assert blocked.block == block


async def test_geocoder_cities_boxes_and_circles() -> None:
    dhaka = make_area()
    geocoder = FakeGeocoder({"Dhaka": dhaka})
    assert await geocoder.resolve(CityLocation(name="DHAKA")) == dhaka
    with pytest.raises(LocationNotFound):
        await geocoder.resolve(CityLocation(name="Atlantis"))
    box = await geocoder.resolve(BBoxLocation(bbox=make_bbox()))
    assert box.bbox == make_bbox()
    assert box.source == "literal"
    circle = await geocoder.resolve(
        RadiusLocation(center=GeoPoint(lat=23.8, lng=90.4), radius_m=1000)
    )
    assert circle.bbox.contains(GeoPoint(lat=23.8, lng=90.4))
    assert circle.bbox.max_lat - circle.bbox.min_lat == pytest.approx(2000 / 111_320)
    polar = await geocoder.resolve(
        RadiusLocation(center=GeoPoint(lat=90, lng=180), radius_m=200_000)
    )
    assert polar.bbox.max_lat == 90
    assert polar.bbox.max_lng == 180
    assert len(geocoder.calls) == 5
