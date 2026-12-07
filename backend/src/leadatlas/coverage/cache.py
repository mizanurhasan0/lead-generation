"""In-memory geocode cache for tests and for the CLI without a database."""

from datetime import datetime, timedelta

from leadatlas.domain import Clock, GeoArea


class InMemoryGeocodeCache:
    """Implements ``domain.ports.GeocodeCache`` in a dict; ages come from the injected clock.

    Entries live as long as the process; nothing is evicted except by age at lookup time.
    """

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._entries: dict[str, tuple[GeoArea, datetime]] = {}

    async def get(self, key: str, max_age_s: int) -> GeoArea | None:
        """Return the area stored under ``key`` when it is at most ``max_age_s`` seconds old."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        area, stored_at = entry
        if self._clock.now() - stored_at > timedelta(seconds=max_age_s):
            return None
        return area

    async def put(self, key: str, area: GeoArea) -> None:
        """Store ``area`` under ``key``, stamped with the current time."""
        self._entries[key] = (area, self._clock.now())
