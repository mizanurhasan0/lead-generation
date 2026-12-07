"""Repository ports for scores, profiles, health, exports and maintenance (01-contracts.md 4.6)."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from leadatlas.domain.enums import CanaryMode, ExportFormat, ExportProfile
from leadatlas.domain.ids import BusinessId, ExportId, JobId, UserId
from leadatlas.domain.models import (
    BlockEvent,
    BreakerRecord,
    CanaryRun,
    DriftSample,
    ExportFile,
    LeadFilter,
    LeadScore,
    Page,
    PageRequest,
    ScoreProfile,
    SweepResult,
)


class ScoreRepo(Protocol):
    """Persists lead scores, one per business and profile (``storage``)."""

    async def save_many(self, items: Sequence[tuple[BusinessId, LeadScore]]) -> None:
        """Insert or replace the scores of ``items``."""


class ScoreProfileRepo(Protocol):
    """Stores custom score profiles (``storage``)."""

    async def list(self) -> Sequence[ScoreProfile]:
        """Return every custom profile, by name."""

    async def save(self, profile: ScoreProfile) -> None:
        """Insert or replace ``profile``."""

    async def delete(self, name: str) -> None:
        """Delete the profile called ``name``; ``NotFound`` when there is none."""


class HealthRepo(Protocol):
    """Persists breakers, canary runs, drift samples, blocks and worker heartbeats."""

    async def load_breaker(self, target: str) -> BreakerRecord | None:
        """Return the stored breaker of ``target``, if any."""

    async def save_breaker(self, record: BreakerRecord) -> None:
        """Insert or replace the breaker record of ``record.target``."""

    async def list_breakers(self) -> Sequence[BreakerRecord]:
        """Return every stored breaker record."""

    async def delete_breakers_idle_since(self, before: datetime) -> int:
        """Delete breaker records not updated since ``before``; return how many."""

    async def add_canary_run(self, run: CanaryRun) -> None:
        """Store one canary run."""

    async def last_canary_runs(self, mode: CanaryMode, limit: int) -> Sequence[CanaryRun]:
        """Return the newest ``limit`` runs of ``mode``, newest first."""

    async def add_drift_sample(self, sample: DriftSample) -> None:
        """Store one drift sample."""

    async def drift_samples_since(self, since: datetime) -> Sequence[DriftSample]:
        """Return the samples recorded at or after ``since``, oldest first."""

    async def add_block_event(self, event: BlockEvent) -> None:
        """Store one block event."""

    async def recent_block_events(self, limit: int) -> Sequence[BlockEvent]:
        """Return the newest ``limit`` block events, newest first."""

    async def touch_worker(self, worker_id: str, at: datetime) -> None:
        """Record that ``worker_id`` was alive at ``at``."""

    async def last_worker_seen(self) -> datetime | None:
        """Return the latest heartbeat of any worker, or ``None`` when none was ever seen."""


class ExportRepo(Protocol):
    """Tracks export files (``storage``; 07-export-cli.md 6.2).

    The three status writes are compare-and-set: each answers whether it changed the export, and
    a ``ready`` or ``expired`` export is final, so no write changes it. A ``failed`` export keeps
    its first error and stays failed, except that a whole file may still complete it. Every
    write raises ``NotFound`` for an unknown export.
    """

    async def create(
        self,
        flt: LeadFilter,
        fmt: ExportFormat,
        profile: ExportProfile,
        created_by: UserId | None,
    ) -> ExportFile:
        """Create a ``PENDING`` export."""

    async def get(self, export_id: ExportId) -> ExportFile | None:
        """Return the export, or ``None`` when it does not exist."""

    async def set_running(self, export_id: ExportId) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``RUNNING``.

        Return whether the export was changed: ``False`` when it is ``FAILED``, ``READY`` or
        ``EXPIRED``, which is then left as it is.
        """

    async def set_ready(  # noqa: PLR0913 - signature fixed by 01-contracts.md section 4.6
        self,
        export_id: ExportId,
        *,
        row_count: int,
        size_bytes: int,
        sha256: str,
        path: str,
        expires_at: datetime,
    ) -> bool:
        """Mark a ``PENDING``, ``RUNNING`` or ``FAILED`` export ``READY`` with its finished file
        (any earlier error text is cleared).

        Return whether the export was changed: ``False`` when it is already ``READY`` (the first
        recorded file stands) or ``EXPIRED``.
        """

    async def set_failed(self, export_id: ExportId, error: str) -> bool:
        """Mark a ``PENDING`` or ``RUNNING`` export ``FAILED`` with a short error class text.

        Return whether the export was changed: ``False`` when it is ``FAILED`` (its first error
        stands), ``READY`` or ``EXPIRED``.
        """

    async def list(self, page: PageRequest) -> Page[ExportFile]:
        """Return one page of exports, newest first."""

    async def count_active(self, user_id: UserId | None) -> int:
        """Return how many exports of the user are ``PENDING`` or ``RUNNING``."""

    async def list_stale_running(self, before: datetime) -> Sequence[ExportFile]:
        """Return ``RUNNING`` exports created before ``before``."""


class MaintenanceRepo(Protocol):
    """Purges, privacy erasure and retention sweeps (``storage``; 05-storage.md 12)."""

    async def purge_business(self, business_id: BusinessId) -> bool:
        """Delete the business and its orphaned website; ``False`` if it did not exist."""

    async def purge_job(self, job_id: JobId, *, delete_businesses: bool) -> int:
        """Delete the job; optionally its businesses not linked elsewhere. Return how many."""

    async def forget_email(self, email: str, *, suppress: bool) -> int:
        """Delete every contact with ``email``; optionally suppress it. Return rows deleted."""

    async def sweep(self, now: datetime) -> SweepResult:
        """Delete expired rows; report counts and export files the caller must remove."""

    async def reencrypt_secrets(self) -> int:
        """Re-encrypt stored secrets with the current key; return how many."""
