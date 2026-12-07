"""``--mode detailed`` and ``--mode hybrid`` through the real command and real Chrome.

The product's Maps origin is the loopback fake, which serves the result page as well as the
search endpoint. Marked ``db``; the network guard keeps Chrome offline.
"""

import json
import re

import pytest

from leadatlas.domain import GeoPoint
from tests.fakes.google_server import PREFIX, Reply, SeenRequest, html
from tests.fakes.website_server import AUSTIN_SITES
from tests.integration.e2e import exports
from tests.integration.e2e.fakes import fakes
from tests.integration.e2e.google import AUSTIN, CitySearch, city
from tests.integration.e2e.scenario import E2e
from tests.integration.google.conftest import SEARCH_PAGE

pytestmark = pytest.mark.db

PER_CELL = 30
PAGE = 20
FORBIDDEN = 403
_AT = re.compile(r"@(-?[\d.]+),(-?[\d.]+)")


class MapsSite:
    """Result page plus search endpoint; optionally refuses every request outside Chrome."""

    def __init__(self, *, refuse_fast: bool = False) -> None:
        self.search = CitySearch(city(AUSTIN, AUSTIN_SITES, 150), per_cell=PER_CELL)
        self.refuse_fast = refuse_fast

    def __call__(self, request: SeenRequest) -> Reply:
        if request.path.startswith("/maps/search/"):
            return self._result_page(request)
        if request.path != "/search":
            return html("<html>home</html>")
        if self.refuse_fast and not from_chrome(request):
            return html("<html>forbidden</html>", FORBIDDEN)
        reply = self.search(request)
        count = len(_records(reply.body))
        return Reply(reply.status, reply.body, (*reply.headers, ("x-count", str(count))))

    def _result_page(self, request: SeenRequest) -> Reply:
        found = _AT.search(request.path)
        assert found is not None, request.path
        centre = GeoPoint(lat=float(found[1]), lng=float(found[2]))
        pb = f"!2d{centre.lng}!3d{centre.lat}"
        first = self.search(SeenRequest("/search", {"pb": f"{pb}!7i{PAGE}!8i0"}, {})).body
        page = SEARCH_PAGE.replace("__STATE__", json.dumps(first)).replace("__FIRST__", str(PAGE))
        return html(page.replace("__UNLUCKY__", "").replace("pb=!7i20", f"pb={pb}!7i20"))


def from_chrome(request: SeenRequest) -> bool:
    return "sec-fetch-mode" in request.headers


def _records(body: str) -> list[object]:
    return list(json.loads(body.removeprefix(PREFIX))[64] or [])


async def search(
    e2e: E2e, site: MapsSite, mode: str
) -> tuple[list[dict[str, str]], list[SeenRequest]]:
    async with fakes(e2e, AUSTIN_SITES, site) as fake:
        done = await e2e.run(
            "search",
            "coffee shop",
            "--center",
            "30.2672,-97.7431",
            "--radius",
            "1km",
            "--country",
            "US",
            "--yes",
            "--mode",
            mode,
            "--enrich",
            "off",
            "--out",
            "a.csv",
            "--profile",
            "full",
            timeout_s=240,
        )
        assert done.code == 0, done.text
        requests = list(fake.google.requests)
    rows = exports.csv_rows(e2e.tmp / "a.csv")
    ids = exports.column(rows, "place_id")
    assert ids and len(set(ids)) == len(ids)
    jobs = await e2e.db.rows("SELECT status FROM job")
    assert [str(row["status"]) for row in jobs] == ["completed"]
    return rows, requests


@pytest.mark.usefixtures("guard")
async def test_detailed_search_scrolls_in_chrome(e2e: E2e) -> None:
    rows, requests = await search(e2e, MapsSite(), "detailed")
    assert any(r.path.startswith("/maps/search/") for r in requests)
    assert any(r.path == "/search" and r.offset == PAGE for r in requests), "never scrolled"
    assert all(from_chrome(r) for r in requests if r.path == "/search")
    assert len(rows) > PAGE


@pytest.mark.usefixtures("guard")
async def test_hybrid_stays_on_the_fast_path_when_it_works(e2e: E2e) -> None:
    rows, requests = await search(e2e, MapsSite(), "hybrid")
    assert not any(r.path.startswith("/maps/search/") for r in requests)
    assert len(rows) > PAGE


@pytest.mark.usefixtures("guard")
async def test_hybrid_falls_back_to_chrome_when_fast_is_refused(e2e: E2e) -> None:
    e2e.settings["LEADATLAS_BREAKER_COOLDOWN_S"] = '{"http_403": 1}'
    rows, requests = await search(e2e, MapsSite(refuse_fast=True), "hybrid")
    assert any(r.path == "/search" and not from_chrome(r) for r in requests), "fast never tried"
    assert any(r.path.startswith("/maps/search/") for r in requests), "no browser fallback"
    assert len(rows) > PAGE
