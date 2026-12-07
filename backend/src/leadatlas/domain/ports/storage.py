"""Repository ports (01-contracts.md section 4.6)."""

from collections.abc import AsyncIterator, Awaitable, Sequence
from datetime import datetime
from typing import Protocol

from leadatlas.domain.base import DomainModel
from leadatlas.domain.enums import (
    CellStatus,
    JobStatus,
    StopReason,
    TruncationReason,
    WebsiteKind,
)
from leadatlas.domain.ids import BusinessId, CellId, JobId, UserId, WebsiteId
from leadatlas.domain.models import (
    Cell,
    CellRecord,
    GeoArea,
    Job,
    JobCounts,
    JobSpec,
    LeadFilter,
    LeadView,
    Page,
    PageRequest,
    PhoneNumber,
    Place,
    Progress,
    WebsiteProfile,
)

# ---------------------------------------------------------------- 4.6 repositories


class UpsertResult(DomainModel):
    """Outcome of upserting one place."""

    business_id: BusinessId
    created: bool
    changed_fields: frozenset[str]


class BusinessRepo(Protocol):
    """Persists deduplicated businesses (``storage``)."""

    async def upsert(
        self,
        place: Place,
        phone: PhoneNumber | None,
        website_kind: WebsiteKind,
        *,
        website_domain: str | None = None,
    ) -> UpsertResult:
        """Insert or merge ``place``; existing values are never replaced by ``None``.

        ``website_domain`` is the registrable domain from ``WebsiteClassifier``; it joins the
        business to its website profile.
        """

    async def get(self, business_id: BusinessId) -> LeadView | None:
        """Return the lead, or ``None`` when it does not exist."""

    def search(self, flt: LeadFilter, page: PageRequest) -> Awaitable[Page[LeadView]]:
        """Return one page of leads matching ``flt``."""

    def stream(self, flt: LeadFilter) -> AsyncIterator[LeadView]:
        """Yield every lead matching ``flt`` in the filter's sort order, from one snapshot."""

    async def mark_detail_checked(self, business_id: BusinessId, at: datetime) -> None:
        """Record that a clean detail lookup ran for the business at ``at``."""


class WebsiteRepo(Protocol):
    """Caches website profiles per registrable domain (``storage``)."""

    async def get_fresh(self, domain: str, max_age_s: int) -> WebsiteProfile | None:
        """Return the cached profile if it is fresh.

        Conclusive statuses (``HTTP``, ``RENDERED``, ``TOO_LARGE``, ``NON_HTML``,
        ``UNSAFE_TARGET``) may be ``max_age_s`` old; others at most ``website_failure_ttl_s``.
        """

    async def save(self, profile: WebsiteProfile) -> WebsiteId:
        """Store ``profile`` and return its id."""


class JobRepo(Protocol):
    """Persists jobs, their cells and their results (``storage``)."""

    async def create(self, spec: JobSpec, created_by: UserId | None) -> Job:
        """Create a ``PENDING`` job."""

    async def get(self, job_id: JobId) -> Job | None:
        """Return the job, or ``None`` when it does not exist."""

    async def list(self, page: PageRequest) -> Page[Job]:
        """Return one page of jobs."""

    async def transition(
        self,
        job_id: JobId,
        *,
        expected: frozenset[JobStatus],
        to: JobStatus,
        stop_reason: StopReason | None = None,
        error: str | None = None,
    ) -> bool:
        """Move the job to ``to`` if its status is in ``expected``; ``False`` if it was not.

        Raises ``NotFound`` for an unknown job and ``InvalidInput`` for an illegal move, a
        ``PARTIAL`` without ``stop_reason`` or a ``FAILED`` without ``error``.
        """

    async def prepare_resume(self, job_id: JobId) -> bool:
        """Return a ``PARTIAL``/``CANCELLED``/``FAILED`` job to ``PENDING`` with its cells reset.

        ``False`` when the job is in another status.
        """

    async def set_area(self, job_id: JobId, area: GeoArea) -> None:
        """Store the resolved area of the job, reused on resume."""

    async def update_progress(self, job_id: JobId, progress: Progress) -> None:
        """Replace the job's progress counters."""

    async def request_cancel(self, job_id: JobId) -> None:
        """Ask a running job to stop cooperatively."""

    async def is_cancel_requested(self, job_id: JobId) -> bool:
        """Return whether cancellation was requested."""

    async def add_cells(self, job_id: JobId, keyword: str, cells: Sequence[Cell]) -> None:
        """Persist ``cells`` for ``keyword`` as ``PENDING``, idempotent, keeping their order."""

    async def claim_next_cell(self, job_id: JobId) -> tuple[str, Cell] | None:
        """Mark the next pending cell ``RUNNING`` and return ``(keyword, cell)``."""

    async def finish_cell(  # noqa: PLR0913 - signature fixed by 01-contracts.md section 4.6
        self,
        job_id: JobId,
        keyword: str,
        cell_id: CellId,
        status: CellStatus,
        *,
        found: int,
        new: int,
        truncated_reason: TruncationReason | None = None,
    ) -> None:
        """Record the final status and counts of one ``RUNNING`` cell (``PENDING`` releases it)."""

    async def list_cells(self, job_id: JobId) -> Sequence[CellRecord]:
        """Return every cell of the job, by depth then planner order."""

    async def get_counts(self, job_id: JobId) -> JobCounts:
        """Return the job's counters as stored in its rows."""

    async def link_result(
        self, job_id: JobId, business_id: BusinessId, *, distance_m: float | None, in_area: bool
    ) -> bool:
        """Link a business to the job; return ``True`` if it is new to this job."""

    async def list_detail_candidates(
        self, job_id: JobId, *, required: frozenset[str], recheck_after_s: int
    ) -> Sequence[tuple[BusinessId, Place]]:
        """Return in-area results missing a ``required`` field and not checked recently.

        Ordered by distance (unknown last), then business id.
        """

    async def reset_running_cells(self, job_id: JobId) -> int:
        """Return ``RUNNING`` cells to ``PENDING`` for resume and return how many."""

    async def list_unfinished(self) -> Sequence[Job]:
        """Return the ``PENDING`` and ``RUNNING`` jobs, oldest first."""
