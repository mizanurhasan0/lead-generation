"""In-memory fakes for every storage port.

The business, website and job fakes (``repos_business``, ``repos_website``, ``repos_job``) share
one ``MemoryStore`` and apply the storage module's pure dedup, merge, save and paging rules; the
shared repository contract suite (``tests/contract/repos``) runs against them and against SQL.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from leadatlas.domain import (
    BlockEvent,
    BreakerRecord,
    BusinessId,
    CanaryMode,
    CanaryRun,
    Clock,
    DriftSample,
    ExportFile,
    ExportFormat,
    ExportId,
    ExportProfile,
    ExportStatus,
    GeoArea,
    JobId,
    LeadFilter,
    LeadScore,
    NotFound,
    Page,
    PageRequest,
    ScoreProfile,
    SweepResult,
    UserId,
)
from leadatlas.storage import cursor
from leadatlas.storage.admin_repos import EXPORT_SCOPE
from leadatlas.storage.repositories import Repositories
from tests.fakes.repos_business import InMemoryBusinessRepo
from tests.fakes.repos_job import InMemoryJobRepo
from tests.fakes.repos_store import FAKE_CURSOR_KEY, MemoryStore
from tests.fakes.repos_website import InMemoryWebsiteRepo

ACTIVE_EXPORTS = frozenset({ExportStatus.PENDING, ExportStatus.RUNNING})
"""Statuses of an export still being attempted: they take ``set_running`` and ``set_failed``."""
COMPLETABLE_EXPORTS = ACTIVE_EXPORTS | {ExportStatus.FAILED}
"""Statuses that take ``set_ready``: a failed export is completed by a whole file."""

__all__ = [
    "FakeMaintenanceRepo",
    "InMemoryBusinessRepo",
    "InMemoryExportRepo",
    "InMemoryGeocodeCache",
    "InMemoryHealthRepo",
    "InMemoryJobRepo",
    "InMemoryScoreProfileRepo",
    "InMemoryScoreRepo",
    "InMemoryWebsiteRepo",
    "MemoryStore",
    "PurgeCall",
    "in_memory_repositories",
]


class InMemoryScoreRepo:
    """Keeps the latest score per (business, profile).

    With a ``store`` the scores are visible to ``InMemoryBusinessRepo`` and an unknown business
    raises ``NotFound`` like the foreign key of ``lead_score``.
    """

    def __init__(self, store: MemoryStore | None = None) -> None:
        self._store = store
        self.scores: dict[tuple[uuid.UUID, str], LeadScore] = {} if store is None else store.scores

    async def save_many(self, items: Sequence[tuple[BusinessId, LeadScore]]) -> None:
        """Insert or replace each score."""
        if self._store is not None:
            missing = [b for b, _ in items if b not in self._store.businesses]
            if missing:
                msg = f"no business {missing[0]}"
                raise NotFound(msg)
        for business_id, score in items:
            self.scores[(business_id, score.profile)] = score


class InMemoryScoreProfileRepo:
    """Custom score profiles by name."""

    def __init__(self, profiles: Sequence[ScoreProfile] = ()) -> None:
        self._profiles = {p.name: p for p in profiles}

    async def list(self) -> Sequence[ScoreProfile]:
        """Return the profiles sorted by name."""
        return tuple(self._profiles[name] for name in sorted(self._profiles))

    async def save(self, profile: ScoreProfile) -> None:
        """Insert or replace ``profile``."""
        self._profiles[profile.name] = profile

    async def delete(self, name: str) -> None:
        """Delete ``name``; ``NotFound`` when it does not exist."""
        if self._profiles.pop(name, None) is None:
            msg = f"no score profile {name!r}"
            raise NotFound(msg)


class InMemoryGeocodeCache:
    """Geocode cache with ages measured on the injected clock."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._entries: dict[str, tuple[GeoArea, datetime]] = {}

    async def get(self, key: str, max_age_s: int) -> GeoArea | None:
        """Return the entry when it is at most ``max_age_s`` old."""
        entry = self._entries.get(key)
        if entry is None or self._clock.now() - entry[1] > timedelta(seconds=max_age_s):
            return None
        return entry[0]

    async def put(self, key: str, area: GeoArea) -> None:
        """Store ``area`` stamped with the current time."""
        self._entries[key] = (area, self._clock.now())


class InMemoryHealthRepo:
    """Breakers, canary runs, drift samples, block events and heartbeats in lists and dicts."""

    def __init__(self) -> None:
        self.breakers: dict[str, BreakerRecord] = {}
        self.canary_runs: list[CanaryRun] = []
        self.drift_samples: list[DriftSample] = []
        self.block_events: list[BlockEvent] = []
        self.heartbeats: dict[str, datetime] = {}

    async def load_breaker(self, target: str) -> BreakerRecord | None:
        """Return the stored record of ``target``."""
        return self.breakers.get(target)

    async def save_breaker(self, record: BreakerRecord) -> None:
        """Insert or replace the record."""
        self.breakers[record.target] = record

    async def list_breakers(self) -> Sequence[BreakerRecord]:
        """Return every record, by target."""
        return tuple(self.breakers[t] for t in sorted(self.breakers))

    async def delete_breakers_idle_since(self, before: datetime) -> int:
        """Delete records with ``max(updated_at, open_until) < before`` (running cooldowns stay)."""
        idle = [
            t
            for t, r in self.breakers.items()
            if max(r.updated_at, r.open_until or r.updated_at) < before
        ]
        for target in idle:
            del self.breakers[target]
        return len(idle)

    async def add_canary_run(self, run: CanaryRun) -> None:
        """Store ``run``."""
        self.canary_runs.append(run)

    async def last_canary_runs(self, mode: CanaryMode, limit: int) -> Sequence[CanaryRun]:
        """Return the newest runs of ``mode``."""
        runs = sorted((r for r in self.canary_runs if r.mode is mode), key=lambda r: r.started_at)
        return tuple(reversed(runs))[:limit]

    async def add_drift_sample(self, sample: DriftSample) -> None:
        """Store ``sample``."""
        self.drift_samples.append(sample)

    async def drift_samples_since(self, since: datetime) -> Sequence[DriftSample]:
        """Return samples recorded at or after ``since``, oldest first."""
        samples = [s for s in self.drift_samples if s.recorded_at >= since]
        return tuple(sorted(samples, key=lambda s: s.recorded_at))

    async def add_block_event(self, event: BlockEvent) -> None:
        """Store ``event``."""
        self.block_events.append(event)

    async def recent_block_events(self, limit: int) -> Sequence[BlockEvent]:
        """Return the newest events."""
        events = sorted(self.block_events, key=lambda e: e.observed_at, reverse=True)
        return tuple(events[:limit])

    async def touch_worker(self, worker_id: str, at: datetime) -> None:
        """Record a heartbeat."""
        self.heartbeats[worker_id] = at

    async def last_worker_seen(self) -> datetime | None:
        """Return the newest heartbeat, if any."""
        return max(self.heartbeats.values(), default=None)


class InMemoryExportRepo:
    """Export records with sequential ids and clock-stamped times."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.exports: dict[ExportId, ExportFile] = {}

    async def create(
        self,
        flt: LeadFilter,
        fmt: ExportFormat,
        profile: ExportProfile,
        created_by: UserId | None,
    ) -> ExportFile:
        """Create a ``PENDING`` export."""
        export = ExportFile(
            id=ExportId(uuid.UUID(int=len(self.exports) + 1)),
            status=ExportStatus.PENDING,
            fmt=fmt,
            profile=profile,
            filter=flt,
            created_by=created_by,
            created_at=self._clock.now(),
        )
        self.exports[export.id] = export
        return export

    async def get(self, export_id: ExportId) -> ExportFile | None:
        """Return the export, if any."""
        return self.exports.get(export_id)

    async def set_running(self, export_id: ExportId) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``RUNNING``; ``False`` when it is failed,
        ready or expired, which is then left as it is."""
        return self._update(export_id, ACTIVE_EXPORTS, status=ExportStatus.RUNNING)

    async def set_ready(  # noqa: PLR0913 - mirrors the port signature
        self,
        export_id: ExportId,
        *,
        row_count: int,
        size_bytes: int,
        sha256: str,
        path: str,
        expires_at: datetime,
    ) -> bool:
        """Mark a pending, running or failed export ``READY`` with its file; ``False`` when it
        is already ready (the first recorded file stands) or expired."""
        return self._update(
            export_id,
            COMPLETABLE_EXPORTS,
            status=ExportStatus.READY,
            row_count=row_count,
            size_bytes=size_bytes,
            sha256=sha256,
            path=path,
            expires_at=expires_at,
            finished_at=self._clock.now(),
            error=None,
        )

    async def set_failed(self, export_id: ExportId, error: str) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``FAILED``; ``False`` when it is failed (its
        first error stands), ready or expired."""
        return self._update(
            export_id,
            ACTIVE_EXPORTS,
            status=ExportStatus.FAILED,
            error=error,
            finished_at=self._clock.now(),
        )

    async def list(self, page: PageRequest) -> Page[ExportFile]:
        """Exports newest first with the same signed keyset cursors as the SQL repository."""
        ordered = sorted(self.exports.values(), key=lambda e: (e.created_at, e.id), reverse=True)
        if page.cursor is not None:
            pos = cursor.decode(FAKE_CURSOR_KEY, page.cursor, EXPORT_SCOPE, "ts")
            ordered = [e for e in ordered if (e.created_at, e.id) < (pos.key, pos.id)]
        chunk = ordered[: page.limit]
        next_cursor = None
        if len(ordered) > page.limit:
            pos = cursor.Position(chunk[-1].created_at, chunk[-1].id)
            next_cursor = cursor.encode(FAKE_CURSOR_KEY, EXPORT_SCOPE, pos)
        total = len(self.exports) if page.with_total and page.cursor is None else None
        return Page[ExportFile](items=tuple(chunk), next_cursor=next_cursor, total=total)

    async def count_active(self, user_id: UserId | None) -> int:
        """Count the user's pending or running exports."""
        return sum(
            1
            for e in self.exports.values()
            if e.created_by == user_id and e.status in ACTIVE_EXPORTS
        )

    async def list_stale_running(self, before: datetime) -> Sequence[ExportFile]:
        """Return running exports created before ``before``."""
        return tuple(
            e
            for e in self.exports.values()
            if e.status is ExportStatus.RUNNING and e.created_at < before
        )

    def _update(
        self, export_id: ExportId, allowed: frozenset[ExportStatus], **fields: object
    ) -> bool:
        """Change the export when its status is one of ``allowed``; ``False`` when it is not.

        Like the SQL ``UPDATE ... WHERE status IN (...)``: one check, so a value read earlier by
        the caller cannot make a final record change.
        """
        current = self.exports.get(export_id)
        if current is None:
            msg = f"no export {export_id}"
            raise NotFound(msg)
        if current.status not in allowed:
            return False
        self.exports[export_id] = ExportFile.model_validate({**current.model_dump(), **fields})
        return True


@dataclass(frozen=True, slots=True)
class PurgeCall:
    """One recorded maintenance call."""

    method: str
    target: object
    flag: bool


class FakeMaintenanceRepo:
    """Records maintenance calls and returns scripted results."""

    def __init__(self, sweep_result: SweepResult | None = None) -> None:
        self._sweep_result = sweep_result or SweepResult()
        self.calls: list[PurgeCall] = []
        self.sweeps: list[datetime] = []

    async def purge_business(self, business_id: BusinessId) -> bool:
        """Record the call; report that the business existed."""
        self.calls.append(PurgeCall("purge_business", business_id, flag=False))
        return True

    async def purge_job(self, job_id: JobId, *, delete_businesses: bool) -> int:
        """Record the call; report no businesses deleted."""
        self.calls.append(PurgeCall("purge_job", job_id, flag=delete_businesses))
        return 0

    async def forget_email(self, email: str, *, suppress: bool) -> int:
        """Record the call; report no rows deleted."""
        self.calls.append(PurgeCall("forget_email", email, flag=suppress))
        return 0

    async def sweep(self, now: datetime) -> SweepResult:
        """Record the time and return the scripted result."""
        self.sweeps.append(now)
        return self._sweep_result

    async def reencrypt_secrets(self) -> int:
        """Record the call; report nothing re-encrypted."""
        self.calls.append(PurgeCall("reencrypt_secrets", None, flag=False))
        return 0


def in_memory_repositories(clock: Clock, store: MemoryStore | None = None) -> Repositories:
    """Every storage port as an in-memory fake; business, website, job and scores share a store."""
    shared = store or MemoryStore()
    return Repositories(
        businesses=InMemoryBusinessRepo(clock, shared),
        websites=InMemoryWebsiteRepo(clock, shared),
        jobs=InMemoryJobRepo(clock, shared),
        scores=InMemoryScoreRepo(shared),
        score_profiles=InMemoryScoreProfileRepo(),
        geocode_cache=InMemoryGeocodeCache(clock),
        health=InMemoryHealthRepo(),
        exports=InMemoryExportRepo(clock),
        maintenance=FakeMaintenanceRepo(),
    )
