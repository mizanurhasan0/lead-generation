"""Per-job parser drift accounting and the drift trip-wire (06 B5.5)."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import structlog

from leadatlas.domain import (
    Clock,
    CollectResult,
    DetailResult,
    DriftSample,
    DriftSource,
    HealthRepo,
    JobId,
    JobStage,
    Place,
    Settings,
)
from leadatlas.reliability.canary_rules import field_present, ratio, tracked_fields
from leadatlas.reliability.clock import IdFactory

TRIP_WIRE_FIELDS = ("location", "primary_category")
"""Fields whose collapse means records are hollow (06 B5.5)."""

_log = structlog.get_logger(__name__)


class DriftCounter:
    """Running totals of one job stage: places, non-null counts per tracked field, parser
    fallback hits and warnings."""

    def __init__(self, stage: JobStage, fields: Sequence[str]) -> None:
        self.stage = stage
        self._fields = (*fields, *(f for f in TRIP_WIRE_FIELDS if f not in fields))
        self.places = 0
        self.fill: Counter[str] = Counter(dict.fromkeys(self._fields, 0))
        self.fallback_hits: Counter[str] = Counter()
        self.warnings = 0

    @classmethod
    def from_settings(cls, stage: JobStage, settings: Settings) -> "DriftCounter":
        """A counter tracking the critical and important fields of ``canary_min_fill``."""
        return cls(stage, tracked_fields(settings.canary_min_fill))

    def add_collect(self, result: CollectResult) -> None:
        """Count the places, fallback hits and warnings of one collect call."""
        self._add_places(result.places, result.fallback_hits, len(result.warnings))

    def add_detail(self, result: DetailResult) -> None:
        """Count the merged place, fallback hits and warnings of one detail call."""
        self._add_places((result.place,), result.fallback_hits, len(result.warnings))

    def _add_places(
        self, places: Sequence[Place], fallback_hits: Mapping[str, int], warnings: int
    ) -> None:
        self.places += len(places)
        for place in places:
            for name in self._fields:
                if field_present(place, name):
                    self.fill[name] += 1
        self.fallback_hits.update(fallback_hits)
        self.warnings += warnings

    def fill_rate(self, name: str) -> float:
        """Share of counted places with a value for ``name`` (0 with no places)."""
        return ratio(self.fill[name], self.places)


@dataclass(frozen=True, slots=True)
class TripWire:
    """Thresholds of the in-job drift trip-wire."""

    min_places: int
    min_fill: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "TripWire":
        """Read ``drift_trip_min_places`` and ``drift_trip_min_fill``."""
        return cls(settings.drift_trip_min_places, settings.drift_trip_min_fill)

    def tripped(self, counter: DriftCounter) -> bool:
        """True when enough places were counted and a trip-wire field fell below the minimum."""
        if counter.places < self.min_places:
            return False
        return any(counter.fill_rate(name) < self.min_fill for name in TRIP_WIRE_FIELDS)


class DriftRecorder:
    """Writes ``parser_drift`` samples for jobs (``source="job"``) through ``HealthRepo``."""

    def __init__(
        self, health: HealthRepo, clock: Clock, trip_wire: TripWire, new_id: IdFactory
    ) -> None:
        self._health = health
        self._clock = clock
        self._new_id = new_id
        self.trip_wire = trip_wire

    def tripped(self, counter: DriftCounter) -> bool:
        """Whether ``counter`` has crossed the trip-wire (checked by ``jobs`` after each cell)."""
        return self.trip_wire.tripped(counter)

    async def record_job(self, job_id: JobId, counter: DriftCounter) -> DriftSample:
        """Store the sample written at the end of a collect or detail stage."""
        return await self._record(job_id, counter, format_changed=False)

    async def record_format_changed(self, job_id: JobId, counter: DriftCounter) -> DriftSample:
        """Store a sample marking a format change (collector raised it, or the trip-wire)."""
        _log.error("format.changed", job_id=str(job_id), stage=counter.stage, places=counter.places)
        return await self._record(job_id, counter, format_changed=True)

    async def _record(
        self, job_id: JobId, counter: DriftCounter, *, format_changed: bool
    ) -> DriftSample:
        sample = DriftSample(
            id=self._new_id(),
            source=DriftSource.JOB,
            ref_id=str(job_id),
            stage=counter.stage,
            recorded_at=self._clock.now(),
            places=counter.places,
            fill=dict(counter.fill),
            fallback_hits=dict(counter.fallback_hits),
            warnings=counter.warnings,
            format_changed=format_changed,
        )
        await self._health.add_drift_sample(sample)
        return sample
