"""A local fake of the rest of the web: business websites and the Nominatim geocoder.

Dependency-free like ``google_server.py``: a minimal HTTP/1.1 server on ``asyncio.start_server``
bound to 127.0.0.1. The product reaches it through ``site_fetch_gateway`` (every website request,
with its path and the website's own ``Host`` header) and through ``nominatim_base_url``.

Websites: one folder of ``tests/fixtures/sites/`` per host (``SITES``), served unchanged: ``/`` is
``home.html``, ``/contact`` is ``contact.html``, and every other path is 404. Each site answers
``/robots.txt`` with ``Allow: /``. A TLS hello (an ``https`` seed of the crawler) is closed at
once so the plain ``http`` seed follows without waiting for a timeout.

Nominatim: ``/search`` answers ``AREAS`` by the city named in ``q``, and an empty list otherwise.
Every request is kept in ``requests``.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Self
from urllib.parse import parse_qsl, urlsplit

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sites"
ROBOTS = "User-agent: *\nAllow: /\n"
TLS_HELLO = 0x16
"""First byte of a TLS record: what an ``https`` request to this plain server looks like."""


@dataclass(frozen=True, slots=True)
class Site:
    """One fake website: the fixture folder it serves and the Google listing it belongs to.

    ``name``, ``category`` and ``phone`` are what the listing carries: the crawler refuses a
    website whose homepage names neither the listing nor its category (04 section 5).
    """

    folder: str
    host: str
    name: str
    category: str
    country: str
    phone: str | None = None

    @property
    def url(self) -> str:
        """The listing's website URL."""
        return f"https://{self.host}/"

    @property
    def directory(self) -> Path:
        """The fixture folder served for this site."""
        return FIXTURES / self.folder


AUSTIN_SITES: tuple[Site, ...] = (
    Site(
        "plain", "www.brightsidebakery.com", "Brightside Bakery", "Bakery", "US", "(512) 555-0142"
    ),
    Site(
        "jsonld_org",
        "www.northwindplumbing.com",
        "Northwind Plumbing",
        "Plumber",
        "US",
        "+1 512-555-0110",
    ),
    Site("cf_email", "www.harborautorepair.com", "Harbor Auto Repair", "Auto repair shop", "US"),
    Site("junk_emails", "www.myexample.com", "Myexample Print Shop", "Print shop", "US"),
    Site(
        "links_multilang",
        "www.polyglotdental.com",
        "Polyglot Dental Group",
        "Dental clinic",
        "US",
        "+1 512-555-0100",
    ),
    Site(
        "split_inline",
        "www.cedarlanevet.com",
        "Cedar Lane Veterinary Clinic",
        "Veterinarian",
        "US",
        "+1 512 555 0177",
    ),
    Site(
        "obfuscated", "www.lindenhof-physio.de", "Lindenhof Physiotherapie", "Physiotherapist", "DE"
    ),
    Site("tech/wordpress", "www.maplestreetflorist.com", "Maple Street Florist", "Florist", "US"),
    Site("tech/wix", "www.oakhollowyoga.com", "Oak Hollow Yoga", "Yoga studio", "US"),
)
"""Websites of an Austin search: emails of every kind, phones, social profiles, CMS markers."""

DHAKA_SITES: tuple[Site, ...] = (
    Site(
        "credit_footer",
        "www.rahimmotors.com.bd",
        "Rahim Motors",
        "Used car dealer",
        "BD",
        "01712-345678",
    ),
    Site("phones_bd", "www.rahimmotors.net", "Rahim Motors", "Car dealer", "BD", "01712-345678"),
    Site(
        "phones_dotcom",
        "www.dhakaspicekitchen.com",
        "Dhaka Spice Kitchen",
        "Bangladeshi restaurant",
        "BD",
        "01712-345679",
    ),
)
"""Websites of a Dhaka search: Bangladeshi phone numbers."""

AREAS: Mapping[str, dict[str, object]] = {
    "austin": {
        "place_id": 1,
        "osm_type": "relation",
        "osm_id": 1,
        "lat": "30.2672",
        "lon": "-97.7431",
        "display_name": "Austin, Travis County, Texas, United States",
        "boundingbox": ["30.0989", "30.5169", "-97.9384", "-97.5615"],
        "category": "boundary",
        "type": "administrative",
        "addresstype": "city",
        "importance": 0.7,
        "address": {"city": "Austin", "state": "Texas", "country_code": "us"},
    },
    "dhaka": {
        "place_id": 2,
        "osm_type": "relation",
        "osm_id": 2,
        "lat": "23.8103",
        "lon": "90.4125",
        "display_name": "ঢাকা মহানগর, Dhaka Division, Bangladesh",
        "boundingbox": ["23.7099", "23.9198", "90.3444", "90.5226"],
        "category": "boundary",
        "type": "administrative",
        "addresstype": "city",
        "importance": 0.7,
        "address": {"city": "ঢাকা", "country_code": "bd"},
    },
}
"""The two cities a search can resolve; each value is one Nominatim ``jsonv2`` hit."""


@dataclass(frozen=True, slots=True)
class WebRequest:
    """What reached the server."""

    host: str
    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]


@dataclass(slots=True)
class FakeWebServer:
    """The websites of ``sites`` and the geocoder; ``requests`` is the proof of what was asked."""

    sites: Sequence[Site]
    nominatim_down: bool = False
    """Answer Nominatim with 503: the geocoder is unavailable (03 CCR-5)."""
    requests: list[WebRequest] = field(default_factory=list)
    _server: asyncio.Server | None = None
    port: int = 0

    @property
    def origin(self) -> str:
        """``http://127.0.0.1:<port>``: the Nominatim base URL and the website gateway host."""
        return f"http://127.0.0.1:{self.port}"

    @property
    def gateway(self) -> str:
        """The value of ``site_fetch_gateway``."""
        return f"127.0.0.1:{self.port}"

    def hosts(self) -> frozenset[str]:
        """Every host the product may name in a website request."""
        return frozenset(site.host for site in self.sites)

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def asked(self, host: str | None = None) -> list[WebRequest]:
        """The requests received so far, optionally only those with this ``Host``."""
        return [r for r in self.requests if host is None or r.host == host]

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return
        try:
            if head[0] == TLS_HELLO:
                return
            request = _parse(head.decode("latin-1"))
            self.requests.append(request)
            status, body, content_type = self._answer(request)
            _write(writer, status, body, content_type)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    def _answer(self, request: WebRequest) -> tuple[int, bytes, str]:
        if request.host.startswith("127.0.0.1"):
            return self._nominatim(request)
        site = next((s for s in self.sites if s.host == request.host), None)
        if site is None or request.path == "/robots.txt":
            return (200, ROBOTS.encode(), "text/plain") if site else (404, b"", "text/plain")
        page = _page(site, request.path)
        if page is None:
            return 404, b"not found", "text/plain"
        return 200, page, "text/html; charset=utf-8"

    def _nominatim(self, request: WebRequest) -> tuple[int, bytes, str]:
        if self.nominatim_down:
            return 503, b"unavailable", "text/plain"
        city = request.query.get("q", "").strip().casefold()
        hits = [area for name, area in AREAS.items() if city == name]
        return 200, json.dumps(hits).encode(), "application/json; charset=UTF-8"


def _page(site: Site, path: str) -> bytes | None:
    name = "home.html" if path == "/" else path.strip("/").rsplit("/", 1)[-1] + ".html"
    if "/" in name or name.startswith("."):
        return None
    page = site.directory / name
    return page.read_bytes() if page.is_file() else None


def _write(writer: asyncio.StreamWriter, status: int, body: bytes, content_type: str) -> None:
    lines = [
        f"HTTP/1.1 {status} X",
        f"content-length: {len(body)}",
        f"content-type: {content_type}",
    ]
    writer.write(("\r\n".join([*lines, "connection: close", "", ""])).encode("latin-1") + body)


def _parse(head: str) -> WebRequest:
    first, *rest = head.split("\r\n")
    method, target = first.split(" ")[0:2]
    parts = urlsplit(target)
    headers = {}
    for line in rest:
        if ":" in line:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
    return WebRequest(
        headers.get("host", "").lower(), method, parts.path, dict(parse_qsl(parts.query)), headers
    )
