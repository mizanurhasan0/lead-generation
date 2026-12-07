"""The fake Google server as a city of synthetic listings (behaviour for ``FakeGoogleServer``).

Each record is a copy of a real fixture record (``synth_records``) with fresh ids and the fields
of one ``Listing``: name, phone, website, category and address come from a ``Site``
(``tests.fakes.website_server``), so the crawler finds the listing's own website behind the
link. Slots that carry real identifiers of the fixture businesses (photos, review and order
links, address parts) are replaced. Every listing lies about a kilometre from its city's centre,
so it is in area.

``CitySearch`` answers a search for one cell: the cell's own window of the city's listings, by
pb offset. Neighbouring cells overlap, as real ones do, so a job sees the same place twice.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from leadatlas.domain import GeoPoint
from tests.fakes.google_server import Reply, SeenRequest, empty_body, search_body, synth_records
from tests.fakes.google_server import html as google_html
from tests.fakes.website_server import Site

AUSTIN = "search_state_austin.txt"
DHAKA = "search_state_dhaka.txt"
CENTRES: dict[str, GeoPoint] = {
    AUSTIN: GeoPoint(lat=30.2672, lng=-97.7431),
    DHAKA: GeoPoint(lat=23.8103, lng=90.4125),
}
CITY: dict[str, tuple[str, str, str, str, str]] = {
    AUSTIN: ("Austin", "78701", "Texas", "US", "United States"),
    DHAKA: ("Dhaka", "1212", "Dhaka", "BD", "Bangladesh"),
}
"""Per template: city, postal code, region, ISO country, country name."""
UNUSUAL_TRAFFIC_HTML = (
    "<html><head><title>Sorry</title></head><body><p>Our systems have detected unusual traffic "
    "from your computer network.</p></body></html>"
)
HTTP_TOO_MANY = 429

# Positions inside the fixture record layout (the S1-verified slots of maps/paths.py).
NAME, WEBSITE, COORDS, CATEGORIES, ADDRESS = 11, 7, 9, 13, 39
NAME_ADDRESS, ADDRESS_LINES, PHOTOS, PHONE, ADDRESS_PARTS = 18, 2, 37, 178, 183
ORDER_LINKS, RESERVATION_LINKS, RATING_BLOCK, REVIEW_LINKS = 75, 46, 4, 3
PARTS = 1
"""``183[1]``: neighbourhood, street, street, city, postal code, region, country."""
PART_STREET, PART_CITY, PART_POSTAL, PART_REGION, PART_COUNTRY = 1, 3, 4, 5, 6
DISTRICT = "Fixture District"
CELL_PRECISION = 10_000
"""A cell centre is rounded to 1/10 000 degree (about 11 m) to number its cell."""
CELL_STRIDE = 7
"""Where a cell's window starts inside the city: ``number * stride`` modulo the listings."""
_PB_CENTRE = re.compile(r"!2d(-?\d+(?:\.\d+)?)!3d(-?\d+(?:\.\d+)?)")


@dataclass(frozen=True, slots=True)
class Listing:
    """One synthetic business: a website's business as a Google listing would show it."""

    n: int
    site: Site
    name: str
    phone: str | None
    address: str
    location: GeoPoint


@dataclass(frozen=True, slots=True)
class City:
    """A city the fake knows: its fixture template and its pool of listings."""

    template: str
    listings: tuple[Listing, ...]

    def record(self, listing: Listing) -> list[object]:
        """The fixture-format record of ``listing``."""
        return _record(self.template, listing)


def city(template: str, sites: Sequence[Site], count: int) -> City:
    """``count`` listings around the centre of ``template``, each behind one of ``sites``."""
    name, postal, _, _, _ = CITY[template]
    centre = CENTRES[template]
    listings = []
    for n in range(count):
        site = sites[n % len(sites)]
        listings.append(
            Listing(
                n,
                site,
                f"{site.name} {n // len(sites) + 1}",
                site.phone,
                f"{100 + n} Fixture Avenue, {name} {postal}",
                GeoPoint(
                    lat=round(centre.lat + (n % 20 - 10) / 1000, 6),
                    lng=round(centre.lng + (n // 20 - 5) / 1000, 6),
                ),
            )
        )
    return City(template, tuple(listings))


def cell_number(centre: GeoPoint) -> int:
    """A stable number for the cell a search was sent for, from its centre."""
    return round(centre.lat * CELL_PRECISION) * 1_000_003 + round(centre.lng * CELL_PRECISION)


def window(city_: City, centre: GeoPoint, per_cell: int) -> tuple[int, int]:
    """Where the listings of the cell around ``centre`` start, and how many there are."""
    return (cell_number(centre) * CELL_STRIDE) % len(city_.listings), min(
        per_cell, len(city_.listings)
    )


def served(city_: City, centre: GeoPoint, per_cell: int) -> tuple[Listing, ...]:
    """Every listing the cell around ``centre`` returns over all of its pages."""
    start, count = window(city_, centre, per_cell)
    size = len(city_.listings)
    return tuple(city_.listings[(start + i) % size] for i in range(count))


def cell_centre(request: SeenRequest) -> GeoPoint:
    """The centre of the cell a search request was sent for (read from its ``pb``)."""
    match = _PB_CENTRE.search(request.query.get("pb", ""))
    if match is None:
        msg = "a search request carries the centre of its cell in the pb"
        raise ValueError(msg)
    return GeoPoint(lat=float(match[2]), lng=float(match[1]))


@dataclass(slots=True)
class CitySearch:
    """The server's ``behaviour``: every cell gets its own window of the city.

    After ``until`` answers, every further answer is ``then`` (a scripted refusal) or an empty
    result; ``answers`` counts the answers that carried a page.
    """

    city: City
    per_cell: int
    until: int | None = None
    then: Reply | None = None
    answers: int = field(default=0)

    def __call__(self, request: SeenRequest) -> Reply:
        if self.until is not None and self.answers >= self.until:
            return self.then if self.then is not None else Reply(body=empty_body())
        self.answers += 1
        return self._page(request)

    def _page(self, request: SeenRequest) -> Reply:
        start, count = window(self.city, cell_centre(request), self.per_cell)
        remaining = count - request.offset
        if remaining <= 0:
            return Reply(body=empty_body())
        size = len(self.city.listings)
        first = start + request.offset
        page = [
            self.city.listings[(first + i) % size] for i in range(min(request.page_size, remaining))
        ]
        return Reply(body=search_body([self.city.record(listing) for listing in page]))


def refused(kind: str) -> Reply:
    """A scripted refusal: ``"429"`` or ``"unusual_traffic"``."""
    if kind == "429":
        return Reply(HTTP_TOO_MANY, "too many requests")
    return google_html(UNUSUAL_TRAFFIC_HTML)


def _record(template: str, listing: Listing) -> list[object]:
    """The fixture-format record of ``listing``: the template's shape, the listing's fields."""
    name, postal, region, country, country_name = CITY[template]
    street = listing.address.split(",")[0]
    record = synth_records(1, start=listing.n, template=template)[0]
    record[NAME] = listing.name
    record[COORDS] = [None, None, listing.location.lat, listing.location.lng]
    record[WEBSITE] = [listing.site.url, listing.site.host.removeprefix("www."), None, None, None]
    record[CATEGORIES] = [listing.site.category]
    record[ADDRESS] = listing.address
    record[NAME_ADDRESS] = f"{listing.name}, {listing.address}"
    record[ADDRESS_LINES] = [street, f"{name}, {region} {postal}", country_name]
    record[PHONE] = None if listing.phone is None else [[listing.phone]]
    record[PHOTOS] = None
    record[ORDER_LINKS] = None
    record[RESERVATION_LINKS] = None
    _list(record, RATING_BLOCK)[REVIEW_LINKS] = None
    parts = _list(_list(record, ADDRESS_PARTS), PARTS)
    parts[PART_STREET], parts[PART_STREET + 1] = street, street
    parts[PART_CITY], parts[PART_POSTAL] = name, postal
    parts[PART_REGION], parts[PART_COUNTRY] = region, country
    parts[0] = DISTRICT
    return record


def _list(holder: list[object], index: int) -> list[object]:
    """The list at ``holder[index]`` (a fixture record is nested lists); never a guess."""
    value = holder[index]
    if not isinstance(value, list):
        msg = f"slot {index} of a fixture record is not a list"
        raise ValueError(msg)
    return value
