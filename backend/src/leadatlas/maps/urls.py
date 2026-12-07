"""Google URLs: hosts, the search and place URLs, place-link parsing (02-maps.md §3.1, §4.1, §4.4).

``hl`` is appended by these builders to every Google URL we open, including harvested place
links, so no request escapes the language pin (02 §14).
"""

import re
from dataclasses import dataclass
from urllib.parse import SplitResult, parse_qsl, quote, urlencode, urlsplit, urlunsplit

from leadatlas.domain import CellQuery
from leadatlas.maps.tuning import COORD_DECIMALS

GOOGLE_ORIGIN = "https://www.google.com"
"""S1: the fast-search endpoint and Maps live on this host.

The default of ``maps_google_origin``: every Maps URL is built from that setting, so the
offline tests can point the whole module at a fake server.
"""
SEARCH_PATH = "/search"
MAPS_HOSTS = frozenset({"www.google.com", "maps.google.com"})
"""Hosts whose ``/search?tbm=map`` responses carry business records (ADR-0004)."""
MAPS_HOME_PATH = "/maps"
PLACE_PATH_MARKER = "/maps/place/"
SEARCH_PATH_MARKER = "/maps/search/"
CONSENT_HOST_PREFIX = "consent."
CONSENT_PARENT_DOMAINS = ("google.", "youtube.")
"""A consent interstitial lives on ``consent.google.<tld>`` or ``consent.youtube.com``."""

_MAX_HREF_CHARS = 4_096
_HEX_PAIR = re.compile(r"!1s(0x[0-9a-fA-F]{1,16}:0x[0-9a-fA-F]{1,16})(?=!|$|\?)")
_LAT = re.compile(r"!3d(-?\d{1,3}(?:\.\d{1,12})?)(?=!|$|\?)")
_LNG = re.compile(r"!4d(-?\d{1,3}(?:\.\d{1,12})?)(?=!|$|\?)")
_FEATURE = re.compile(r"!16s([^!?#]{1,200})")
_PLACE_ID = re.compile(r"!19s(ChIJ[A-Za-z0-9_-]{10,250})(?=!|$|\?)")


def fast_search_params(
    keyword: str, *, pb: str, language: str, country_code: str | None
) -> dict[str, str]:
    """Query parameters of one fast-search request (02 §3.1), in the order the browser uses."""
    params = {"tbm": "map", "authuser": "0", "hl": language}
    if country_code is not None:
        params["gl"] = country_code.lower()
    params["q"] = keyword
    params["pb"] = pb
    return params


def maps_search_url(query: CellQuery, *, language: str, origin: str = GOOGLE_ORIGIN) -> str:
    """Direct-navigation URL of a Maps search (02 §4.1): ``/maps/search/<kw>/@lat,lng,zoomz``."""
    center = query.cell.center
    lat = f"{center.lat:.{COORD_DECIMALS}f}"
    lng = f"{center.lng:.{COORD_DECIMALS}f}"
    params = {"hl": language}
    if query.country_code is not None:
        params["gl"] = query.country_code.lower()
    path = f"{SEARCH_PATH_MARKER}{quote(query.keyword, safe='')}/@{lat},{lng},{query.cell.zoom}z"
    return f"{origin}{path}?{urlencode(params)}"


def with_language(url: str, language: str) -> str:
    """``url`` with ``hl`` set to ``language`` (any earlier ``hl`` is replaced)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "hl"]
    query.append(("hl", language))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def on_maps_host(parts: SplitResult, origin: str) -> bool:
    """Whether ``parts`` names Google Maps itself, or the configured origin when that is
    another server: then only it counts, and nothing loaded from Google is a Maps page."""
    if urlsplit(origin).netloc.lower() in MAPS_HOSTS:
        return (parts.hostname or "").lower() in MAPS_HOSTS
    return parts.netloc.lower() == urlsplit(origin).netloc.lower()


def is_search_response(url: str, *, origin: str = GOOGLE_ORIGIN) -> bool:
    """Whether ``url`` is a ``/search?tbm=map`` request on a Maps host (branch N, 02 §4.4)."""
    parts = urlsplit(url)
    if not on_maps_host(parts, origin) or parts.path != SEARCH_PATH:
        return False
    return ("tbm", "map") in parse_qsl(parts.query)


def is_maps_link(link: str) -> bool:
    """Whether ``link`` points at a Maps host, the only kind this process ever opens."""
    return (urlsplit(link).hostname or "").lower() in MAPS_HOSTS


def on_origin(link: str, origin: str) -> str:
    """``link`` as this process opens it: served from ``origin`` when that is not Google itself.

    A link on a Maps host keeps its path, query and fragment and takes the configured scheme
    and network location, so no page is ever requested from Google under another origin. With
    the real origin, and for a link that is not on a Maps host, ``link`` is returned unchanged.
    """
    parts = urlsplit(link)
    target = urlsplit(origin)
    if target.netloc.lower() in MAPS_HOSTS or (parts.hostname or "").lower() not in MAPS_HOSTS:
        return link
    return urlunsplit((target.scheme, target.netloc, parts.path, parts.query, parts.fragment))


def is_consent_host(url: str) -> bool:
    """Whether ``url`` is on a Google or YouTube consent host (02 §7)."""
    host = (urlsplit(url).hostname or "").lower()
    if not host.startswith(CONSENT_HOST_PREFIX):
        return False
    rest = host.removeprefix(CONSENT_HOST_PREFIX)
    return rest.startswith(CONSENT_PARENT_DOMAINS)


def is_maps_document(url: str) -> bool:
    """Whether ``url`` is a Maps page (``/maps...`` on a Maps host).

    Such a document's body lists businesses: what it says about them is never a block marker
    (decision (c)), only its ``<title>`` may be.
    """
    parts = urlsplit(url)
    return (parts.hostname or "").lower() in MAPS_HOSTS and parts.path.startswith(MAPS_HOME_PATH)


def is_place_url(url: str) -> bool:
    """Whether the page is a single place (``/maps/place/``), e.g. after a one-result redirect."""
    return PLACE_PATH_MARKER in urlsplit(url).path


def is_search_page(url: str) -> bool:
    """Whether the page is still a Maps search page."""
    return SEARCH_PATH_MARKER in urlsplit(url).path


@dataclass(frozen=True, slots=True)
class PlaceHref:
    """Tokens read from a ``/maps/place/`` link (02 §4.4 branch D); unknown parts are ``None``."""

    data_id: str | None = None
    lat: float | None = None
    lng: float | None = None
    feature_id: str | None = None
    place_id: str | None = None


def parse_place_href(href: str) -> PlaceHref:
    """Read the hex pair, coordinates, feature id and place id from a place link.

    The token layout (``!1s``, ``!3d``, ``!4d``, ``!16s``, ``!19s``) is UNVERIFIED (spike S2);
    a malformed or oversized link gives an all-``None`` result.
    """
    if len(href) > _MAX_HREF_CHARS or PLACE_PATH_MARKER not in href:
        return PlaceHref()
    data = _first(_HEX_PAIR, href)
    lat = _coordinate(_first(_LAT, href), 90.0)
    lng = _coordinate(_first(_LNG, href), 180.0)
    return PlaceHref(
        data_id=None if data is None else data.lower(),
        lat=lat if lng is not None else None,
        lng=lng if lat is not None else None,
        feature_id=_first(_FEATURE, href),
        place_id=_first(_PLACE_ID, href),
    )


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return None if match is None else match.group(1)


def _coordinate(text: str | None, limit: float) -> float | None:
    if text is None:
        return None
    value = float(text)
    return value if -limit <= value <= limit else None
