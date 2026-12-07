"""``NominatimGeocoder`` over ``httpx.MockTransport`` with a fake limiter and clock (03 A1)."""

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import httpx
import pytest

from leadatlas.coverage import CoverageSettings, InMemoryGeocodeCache, NominatimGeocoder
from leadatlas.domain import (
    BBox,
    BBoxLocation,
    CityLocation,
    GeoArea,
    GeocoderUnavailable,
    GeoPoint,
    InvalidInput,
    LocationNotFound,
    RadiusLocation,
)
from tests.fakes import FakeClock, FakeRateLimiter
from tests.unit.coverage.nominatim_hits import raw_hit

Handler = Callable[[httpx.Request], httpx.Response]
DHAKA = [raw_hit(), raw_hit(addresstype="country", name="Bangladesh", importance=0.9)]


class Rig:
    """A geocoder wired to scripted HTTP responses, recording every request."""

    def __init__(self, handler: Handler, settings: CoverageSettings, pace_s: float = 0.0) -> None:
        self.requests: list[httpx.Request] = []
        self.sent_at: list[datetime] = []
        self.clock = FakeClock()
        self.limiter = FakeRateLimiter(self.clock, wait_s=pace_s)
        self.cache = InMemoryGeocodeCache(self.clock)
        self.settings = settings

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            self.sent_at.append(self.clock.now())
            return handler(request)

        self.client = httpx.AsyncClient(transport=httpx.MockTransport(record))
        self.geocoder = NominatimGeocoder(
            http=self.client,
            limiter=self.limiter,
            clock=self.clock,
            cache=self.cache,
            settings=settings,
        )


@asynccontextmanager
async def rig(
    handler: Handler, settings: CoverageSettings | None = None, pace_s: float = 0.0
) -> AsyncIterator[Rig]:
    r = Rig(handler, settings or CoverageSettings(), pace_s)
    try:
        yield r
    finally:
        await r.client.aclose()


def script(*steps: httpx.Response | Exception) -> Handler:
    queue: Iterator[httpx.Response | Exception] = iter(steps)

    def handler(_: httpx.Request) -> httpx.Response:
        step = next(queue)
        if isinstance(step, Exception):
            raise step
        return step

    return handler


def ok(body: object = DHAKA) -> httpx.Response:
    return httpx.Response(200, json=body)


async def test_nominatim_request_shape() -> None:
    settings = CoverageSettings(
        nominatim_base_url="https://geo.test/", nominatim_contact="ops@example.com"
    )
    async with rig(script(ok()), settings) as r:
        area = await r.geocoder.resolve(CityLocation(name="  Dhaka   City ", country_code="BD"))
    (request,) = r.requests
    assert request.method == "GET"
    assert str(request.url).split("?")[0] == "https://geo.test/search"
    assert dict(request.url.params) == {
        "q": "Dhaka City",
        "format": "jsonv2",
        "limit": "10",
        "addressdetails": "1",
        "layer": "address",
        "accept-language": "en",
        "countrycodes": "bd",
    }
    assert request.headers["User-Agent"] == "LeadAtlas/0.1.0 (ops@example.com)"
    assert "referer" not in request.headers
    assert r.limiter.acquired == ["nominatim"]
    assert area.source == "nominatim"
    assert area.country_code == "BD"


async def test_user_agent_has_no_contact_unless_configured() -> None:
    async with rig(script(ok())) as r:
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert r.requests[0].headers["User-Agent"] == "LeadAtlas/0.1.0"
    assert "countrycodes" not in r.requests[0].url.params


async def test_timeout_setting_reaches_the_request() -> None:
    async with rig(script(ok()), CoverageSettings(nominatim_timeout_s=3.5)) as r:
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert r.requests[0].extensions["timeout"]["read"] == 3.5


async def test_nominatim_retry_and_errors_503_then_200() -> None:
    async with rig(script(httpx.Response(503), ok())) as r:
        area = await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert area.name == "Dhaka, Bangladesh"
    assert r.clock.sleeps == [2.0]
    assert r.limiter.acquired == ["nominatim", "nominatim"]


async def test_three_timeouts_raise_unavailable() -> None:
    timeout = httpx.ReadTimeout("slow")
    async with rig(script(timeout, timeout, timeout)) as r:
        with pytest.raises(GeocoderUnavailable, match=r"timeout.*Try again"):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert r.clock.sleeps == [2.0, 5.0]
    assert r.limiter.count("nominatim") == 3


async def test_connection_errors_and_429_are_retried() -> None:
    steps = (httpx.ConnectError("refused"), httpx.Response(429), ok())
    async with rig(script(*steps)) as r:
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert r.clock.sleeps == [2.0, 5.0]
    assert len(r.requests) == 3


async def test_empty_list_raises_not_found() -> None:
    async with rig(script(ok([]))) as r:
        with pytest.raises(LocationNotFound, match=r"^No place found for 'Atlantis' in GR$"):
            await r.geocoder.resolve(CityLocation(name="Atlantis", country_code="GR"))
    assert r.clock.sleeps == []


async def test_403_is_not_retried() -> None:
    async with rig(script(httpx.Response(403))) as r:
        with pytest.raises(GeocoderUnavailable, match="HTTP 403"):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert len(r.requests) == 1
    assert r.clock.sleeps == []


async def test_non_json_body_is_unavailable_not_not_found() -> None:
    async with rig(script(httpx.Response(200, text="<html>busy</html>"))) as r:
        with pytest.raises(GeocoderUnavailable, match="not JSON"):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
    async with rig(script(ok({"error": "x"}))) as r:
        with pytest.raises(GeocoderUnavailable):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))


async def test_at_most_one_request_per_second() -> None:
    # The limiter (1 request per second in production) is the only pacing; it is acquired
    # before every attempt, retries included.
    steps = (httpx.Response(503), ok(), ok(), ok())
    async with rig(script(*steps), pace_s=1.0) as r:
        for name in ("Dhaka", "Chattogram", "Khulna"):
            await r.geocoder.resolve(CityLocation(name=name))
    assert r.limiter.count("nominatim") == len(r.requests) == 4
    gaps = [b - a for a, b in zip(r.sent_at, r.sent_at[1:], strict=False)]
    assert all(gap >= timedelta(seconds=1) for gap in gaps)


async def test_undecodable_body_is_unavailable_and_not_retried() -> None:
    # A stream, so the body is decoded by the client (not when the test builds the response).
    broken = httpx.Response(
        200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"not gzip")
    )
    async with rig(script(broken)) as r:
        with pytest.raises(GeocoderUnavailable, match="answered unusably"):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert len(r.requests) == 1
    assert r.clock.sleeps == []


async def test_unsupported_protocol_is_unavailable_and_not_retried() -> None:
    async with rig(script(httpx.UnsupportedProtocol("no ftp"))) as r:
        with pytest.raises(GeocoderUnavailable, match="URL is not usable"):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert len(r.requests) == 1
    assert r.clock.sleeps == []


async def test_geocode_cache() -> None:
    async with rig(script(ok(), ok())) as r:
        first = await r.geocoder.resolve(CityLocation(name="Dhaka", country_code="BD"))
        second = await r.geocoder.resolve(CityLocation(name=" dhaka ", country_code="BD"))
        assert len(r.requests) == 1
        assert second.source == "cache"
        assert second.model_copy(update={"source": "nominatim"}) == first
        assert await r.cache.get("city|v1|dhaka|BD", 10) == first
        r.clock.advance(r.settings.geocode_cache_ttl_s + 1)
        third = await r.geocoder.resolve(CityLocation(name="Dhaka", country_code="BD"))
        assert third.source == "nominatim"
        assert len(r.requests) == 2


async def test_cache_ttl_setting_is_used() -> None:
    async with rig(script(ok(), ok()), CoverageSettings(geocode_cache_ttl_s=60)) as r:
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
        r.clock.advance(61)
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
    assert len(r.requests) == 2


async def test_not_found_is_not_cached() -> None:
    async with rig(script(ok([]), ok())) as r:
        with pytest.raises(LocationNotFound):
            await r.geocoder.resolve(CityLocation(name="Dhaka"))
        assert (await r.geocoder.resolve(CityLocation(name="Dhaka"))).source == "nominatim"


async def test_cache_hit_reapplies_limits() -> None:
    async with rig(script(ok())) as r:
        await r.geocoder.resolve(CityLocation(name="Dhaka"))
        stricter = NominatimGeocoder(
            http=r.client,
            limiter=r.limiter,
            clock=r.clock,
            cache=r.cache,
            settings=CoverageSettings(coverage_max_area_km2=100.0, coverage_warn_area_km2=50.0),
        )
        with pytest.raises(InvalidInput, match="above the limit of 100 km²"):
            await stricter.resolve(CityLocation(name="Dhaka"))
    assert len(r.requests) == 1


def _no_http(_: httpx.Request) -> httpx.Response:
    raise AssertionError("literal locations must not touch the network")


async def test_literal_locations_need_no_network() -> None:
    async with rig(_no_http) as r:
        box = await r.geocoder.resolve(
            BBoxLocation(bbox=BBox(min_lat=23.7, min_lng=90.33, max_lat=23.9, max_lng=90.51))
        )
        circle = await r.geocoder.resolve(
            RadiusLocation(center=GeoPoint(lat=23.8103, lng=90.4125), radius_m=5_000)
        )
    assert box.name == "bbox 23.70000,90.33000,23.90000,90.51000"
    assert (box.source, box.country_code, box.radius_m) == ("literal", None, None)
    assert box.center == box.bbox.center()
    assert circle.name == "radius 5000 m around 23.8103,90.4125"
    assert circle.radius_m == 5_000
    assert circle.center == GeoPoint(lat=23.8103, lng=90.4125)
    assert circle.bbox.min_lat == 23.765109
    assert r.limiter.acquired == []


async def test_sanity_limits() -> None:
    async with rig(_no_http) as r:
        with pytest.raises(
            InvalidInput,
            match=r"covers about [\d ]+ km², above the limit of "
            r"200 000 km²\. Search a city or region instead",
        ):
            await r.geocoder.resolve(
                BBoxLocation(bbox=BBox(min_lat=40, min_lng=-10, max_lat=50, max_lng=10))
            )
        with pytest.raises(InvalidInput, match="polar limit or the antimeridian"):
            await r.geocoder.resolve(
                RadiusLocation(center=GeoPoint(lat=84.95, lng=0), radius_m=10_000)
            )
        with pytest.raises(InvalidInput, match="polar limit or the antimeridian"):
            await r.geocoder.resolve(
                BBoxLocation(bbox=BBox(min_lat=85, min_lng=0, max_lat=86, max_lng=1))
            )
        with pytest.raises(InvalidInput, match="bbox is too small; use a radius search"):
            await r.geocoder.resolve(
                BBoxLocation(bbox=BBox(min_lat=10, min_lng=10, max_lat=10.0004, max_lng=10.1))
            )
        big = await r.geocoder.resolve(
            RadiusLocation(center=GeoPoint(lat=45, lng=10), radius_m=200_000)
        )
    assert isinstance(big, GeoArea)


async def test_city_area_over_the_limit_names_the_place() -> None:
    huge = raw_hit(addresstype="country", name="France", box=["41", "51", "-5", "9"])
    async with rig(script(ok([huge]))) as r:
        with pytest.raises(InvalidInput, match=r"^'France' covers about"):
            await r.geocoder.resolve(CityLocation(name="France"))
        assert await r.cache.get("city|v1|france|", 10) is None


async def test_invalid_city_name_makes_no_request() -> None:
    async with rig(_no_http) as r:
        with pytest.raises(InvalidInput, match="2 to 120 characters"):
            await r.geocoder.resolve(CityLocation(name=" x "))
