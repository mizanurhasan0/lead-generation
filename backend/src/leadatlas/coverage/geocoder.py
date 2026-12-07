"""``NominatimGeocoder``: resolves a ``LocationSpec`` to a ``GeoArea`` (03-coverage-scoring.md A1).

Pacing comes only from the injected ``RateLimiter`` (target ``nominatim``) and waits only from
the injected ``Clock``; the geocoder never sleeps on its own.
"""

import json

import httpx
import structlog

from leadatlas.coverage.config import CoverageSettings
from leadatlas.coverage.geo import (
    area_km2,
    bbox_from_radius,
    checked_bbox,
    height_km,
    width_km,
)
from leadatlas.coverage.nominatim import (
    SEARCH_PATH,
    area_from_hit,
    cache_key,
    choose_hit,
    clean_query,
    not_found_message,
    parse_hits,
    search_params,
    user_agent,
)
from leadatlas.domain import (
    TARGET_NOMINATIM,
    BBoxLocation,
    CityLocation,
    Clock,
    GeoArea,
    GeocodeCache,
    GeocoderUnavailable,
    InvalidInput,
    LocationNotFound,
    LocationSpec,
    RadiusLocation,
    RateLimiter,
)

RETRY_WAITS_S = (2.0, 5.0)
"""Waits between the three attempts."""
MIN_BBOX_SIDE_KM = 0.05
HTTP_OK = 200
HTTP_TOO_MANY = 429
HTTP_SERVER_ERROR = 500

_log = structlog.get_logger(__name__)


class _Retryable(Exception):  # noqa: N818 - internal signal, not an error type of the API
    """One attempt failed in a way that another attempt may fix."""


def _thousands(value: float) -> str:
    return f"{round(value):,}".replace(",", " ")


class NominatimGeocoder:
    """Implements ``domain.ports.Geocoder`` with OpenStreetMap Nominatim.

    Boxes and circles resolve without network. City lookups use the persistent cache first;
    only successful lookups are stored. Raises ``LocationNotFound``, ``InvalidInput`` (area
    limits) or ``GeocoderUnavailable``; a network failure is never reported as "not found".
    """

    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        limiter: RateLimiter,
        clock: Clock,
        cache: GeocodeCache,
        settings: CoverageSettings,
    ) -> None:
        self._http = http
        self._limiter = limiter
        self._clock = clock
        self._cache = cache
        self._settings = settings

    async def resolve(self, location: LocationSpec) -> GeoArea:
        """Resolve ``location`` and apply the sanity limits."""
        match location:
            case BBoxLocation():
                b = location.bbox
                area = GeoArea(
                    name=f"bbox {b.min_lat:.5f},{b.min_lng:.5f},{b.max_lat:.5f},{b.max_lng:.5f}",
                    center=b.center(),
                    bbox=checked_bbox(b.min_lat, b.min_lng, b.max_lat, b.max_lng),
                    source="literal",
                )
                if min(height_km(b), width_km(b)) < MIN_BBOX_SIDE_KM:
                    msg = "bbox is too small; use a radius search"
                    raise InvalidInput(msg)
                return self._check_size(area)
            case RadiusLocation():
                c = location.center
                area = GeoArea(
                    name=f"radius {location.radius_m} m around {c.lat},{c.lng}",
                    center=c,
                    bbox=bbox_from_radius(c, location.radius_m),
                    radius_m=location.radius_m,
                    source="literal",
                )
                return self._check_size(area)
            case CityLocation():
                return await self._resolve_city(location)

    async def _resolve_city(self, location: CityLocation) -> GeoArea:
        query = clean_query(location.name)
        key = cache_key(location.name, location.country_code)
        cached = await self._cache.get(key, self._settings.geocode_cache_ttl_s)
        if cached is not None:
            # Limits are re-applied because settings may have changed since the lookup.
            return self._check_size(cached.model_copy(update={"source": "cache"}))
        payload = await self._search(query, location.country_code)
        hits = parse_hits(payload)
        if not hits:
            raise LocationNotFound(not_found_message(query, location.country_code))
        hit = choose_hit(hits, location.country_code, name=query)
        area = self._check_size(area_from_hit(hit, query, location.country_code))
        await self._cache.put(key, area)
        return area

    def _check_size(self, area: GeoArea) -> GeoArea:
        checked_bbox(area.bbox.min_lat, area.bbox.min_lng, area.bbox.max_lat, area.bbox.max_lng)
        size = area_km2(area.bbox)
        if size > self._settings.coverage_max_area_km2:
            limit = _thousands(self._settings.coverage_max_area_km2)
            msg = (
                f"'{area.name}' covers about {_thousands(size)} km², above the limit of "
                f"{limit} km². Search a city or region instead, or split it into several jobs."
            )
            raise InvalidInput(msg)
        return area

    async def _search(self, query: str, country_code: str | None) -> object:
        s = self._settings
        url = s.nominatim_base_url.rstrip("/") + SEARCH_PATH
        params = search_params(query, country_code)
        headers = {"User-Agent": user_agent(s.http_user_agent, s.nominatim_contact)}
        reason = ""
        for attempt, wait_s in enumerate((*RETRY_WAITS_S, None), start=1):
            await self._limiter.acquire(TARGET_NOMINATIM)
            try:
                return await self._attempt(url, params, headers)
            except _Retryable as exc:
                reason = str(exc)
                _log.warning("nominatim_attempt_failed", attempt=attempt, reason=reason)
            if wait_s is not None:
                await self._clock.sleep(wait_s)
        msg = f"Geocoder is unavailable ({reason}). Try again in a few minutes."
        raise GeocoderUnavailable(msg)

    async def _attempt(self, url: str, params: dict[str, str], headers: dict[str, str]) -> object:
        try:
            response = await self._http.get(
                url, params=params, headers=headers, timeout=self._settings.nominatim_timeout_s
            )
        except httpx.TimeoutException as exc:
            raise _Retryable("timeout") from exc
        except httpx.UnsupportedProtocol as exc:
            msg = "Geocoder URL is not usable. Check the Nominatim settings."
            raise GeocoderUnavailable(msg) from exc
        except httpx.TransportError as exc:
            raise _Retryable(f"connection error: {type(exc).__name__}") from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            # Undecodable bodies and other protocol failures: another attempt will not help.
            msg = f"Geocoder answered unusably ({type(exc).__name__})"
            raise GeocoderUnavailable(msg) from exc
        status = response.status_code
        if status == HTTP_TOO_MANY or status >= HTTP_SERVER_ERROR:
            raise _Retryable(f"HTTP {status}")
        if status != HTTP_OK:
            msg = f"Geocoder refused the request (HTTP {status}). Check the Nominatim settings."
            raise GeocoderUnavailable(msg)
        try:
            return json.loads(response.content)
        except ValueError as exc:
            msg = "Geocoder answered with a body that is not JSON"
            raise GeocoderUnavailable(msg) from exc
