import json
from pathlib import Path

import httpx
import pytest

from leadatlas.domain import BBox, InvalidInput, OpenDataUnavailable, OpenSource
from leadatlas.enrich import DefaultWebsiteClassifier, LibPhoneNormalizer
from leadatlas.opendata import OsmDownloader, OsmParser, ReadStats, read_batches
from leadatlas.opendata.overture import Skip


def parser() -> OsmParser:
    return OsmParser(LibPhoneNormalizer(), DefaultWebsiteClassifier(), "BD")


def element(**tags: object) -> str:
    base: dict[str, object] = {"name": "Sample Pharmacy", "amenity": "pharmacy"}
    return json.dumps({"type": "node", "id": 7, "lat": 23.78, "lon": 90.41, "tags": base | tags})


def test_parses_a_business() -> None:
    place = parser().read(
        element(
            phone="01712345678",
            email="Info@Sample.example",
            website="https://sample.com.bd",
            **{"addr:street": "Road 7", "addr:city": "Dhaka"},
        )
    )
    assert not isinstance(place, Skip)
    assert (place.source_id, place.source) == ("osm:node/7", OpenSource.OSM)
    assert place.category == "pharmacy"
    assert place.phone is not None
    assert place.phone.e164 == "+8801712345678"
    assert place.email == "info@sample.example"
    assert place.website_url == "https://sample.com.bd"
    assert place.address == "Road 7, Dhaka"
    assert place.confidence is None


def test_way_uses_its_centre_and_facebook_handle_becomes_a_link() -> None:
    line = json.dumps(
        {
            "type": "way", "id": 9, "center": {"lat": 23.7, "lon": 90.4},
            "tags": {"name": "X", "shop": "bakery", "facebook": "xbakery"},
        }
    )  # fmt: skip
    place = parser().read(line)
    assert not isinstance(place, Skip)
    assert place.location.lat == 23.7
    assert place.social_url == "https://www.facebook.com/xbakery"


@pytest.mark.parametrize(
    "line",
    ["not json", "[]", json.dumps({"type": "node", "id": 1, "lat": 1, "lon": 1, "tags": {}}),
     json.dumps({"type": "node", "id": 1, "tags": {"name": "A"}})],
)  # fmt: skip
def test_unusable_lines_are_skipped(line: str) -> None:
    assert parser().read(line) is Skip.UNUSABLE


def test_closed_places_and_hostile_links() -> None:
    assert parser().read(element(**{"disused": "yes"})) is Skip.CLOSED
    place = parser().read(element(website="javascript:alert(1)", email="a@b", phone="x"))
    assert not isinstance(place, Skip)
    assert (place.website_url, place.email, place.phone) == (None, None, None)


def test_reads_batches(tmp_path: Path) -> None:
    path = tmp_path / "d.geojsonseq"
    path.write_text(element() + "\n" + "junk\n" + element(name="B") + "\n")
    stats = ReadStats()
    batches = list(read_batches(path, parser(), stats=stats))
    assert [len(b) for b in batches] == [1]  # same id twice: the repeat is dropped
    assert stats.skipped == 1


BOX = BBox(min_lat=23.7, min_lng=90.3, max_lat=23.8, max_lng=90.4)


def downloader(handler: httpx.MockTransport) -> OsmDownloader:
    return OsmDownloader("https://overpass.test/api", httpx.AsyncClient(transport=handler))


async def test_download_writes_one_element_per_line(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"elements": [{"id": 1}, {"id": 2}]})

    dest = tmp_path / "o" / "d.geojsonseq"
    await downloader(httpx.MockTransport(handle)).download(BOX, dest)
    assert dest.read_text().splitlines() == ['{"id": 1}', '{"id": 2}']
    assert "23.7,90.3,23.8,90.4" in seen[0].content.decode().replace("%2C", ",")
    assert [p.name for p in dest.parent.iterdir()] == ["d.geojsonseq"]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(429),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"elements": []}),
    ],
)
async def test_download_failures_keep_the_old_file(
    tmp_path: Path, response: httpx.Response
) -> None:
    dest = tmp_path / "d.geojsonseq"
    dest.write_text("old")
    with pytest.raises(OpenDataUnavailable):
        await downloader(httpx.MockTransport(lambda _: response)).download(BOX, dest)
    assert dest.read_text() == "old"


async def test_download_refuses_a_huge_area(tmp_path: Path) -> None:
    huge = BBox(min_lat=0, min_lng=0, max_lat=5, max_lng=5)
    with pytest.raises(InvalidInput):
        await OsmDownloader().download(huge, tmp_path / "d")
