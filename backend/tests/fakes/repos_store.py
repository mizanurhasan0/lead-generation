"""Shared in-memory state behind the fake business, website, job and score repositories.

The fakes apply the storage module's pure rules (``identity``, ``merge``, ``website_rules``,
``job_rules``, ``cursor``) to this state, so they dedup, merge and page exactly like the SQL
repositories; the shared contract suite in ``tests/contract/repos`` checks both.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from leadatlas.domain import (
    Cell,
    CellRecord,
    CellStatus,
    GeoArea,
    Job,
    JobId,
    JobSpec,
    JobStatus,
    LeadScore,
    Progress,
    StopReason,
    TruncationReason,
    UserId,
)
from leadatlas.storage.records import BusinessRecord
from leadatlas.storage.website_rules import ContactKey, StoredContact, WebsiteState

FAKE_CURSOR_KEY = b"in-memory-fake-cursor-key-000000"


@dataclass(slots=True)
class JobState:
    """Mutable copy of one ``job`` row."""

    id: JobId
    spec: JobSpec
    progress: Progress
    created_at: datetime
    created_by: UserId | None = None
    status: JobStatus = JobStatus.PENDING
    stop_reason: StopReason | None = None
    error: str | None = None
    area: GeoArea | None = None
    cancel_requested: bool = False
    next_ordinal: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def to_job(self) -> Job:
        """The row as a domain ``Job``."""
        return Job(
            id=self.id,
            spec=self.spec,
            status=self.status,
            stop_reason=self.stop_reason,
            error=self.error,
            progress=self.progress,
            area=self.area,
            created_by=self.created_by,
            created_at=self.created_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
        )


@dataclass(slots=True)
class CellState:
    """Mutable copy of one ``job_cell`` row."""

    keyword: str
    cell: Cell
    ordinal: int
    status: CellStatus = CellStatus.PENDING
    attempts: int = 0
    found: int = 0
    new: int = 0
    truncated_reason: TruncationReason | None = None
    claimed_at: datetime | None = None
    finished_at: datetime | None = None

    def to_record(self) -> CellRecord:
        """The row as a ``CellRecord``."""
        return CellRecord(
            keyword=self.keyword,
            cell=self.cell,
            status=self.status,
            attempts=self.attempts,
            found=self.found,
            new=self.new,
            truncated_reason=self.truncated_reason,
            claimed_at=self.claimed_at,
            finished_at=self.finished_at,
        )


@dataclass(frozen=True, slots=True)
class ResultState:
    """One ``job_result`` row."""

    distance_m: float | None
    in_area: bool
    linked_at: datetime


@dataclass(slots=True)
class MemoryStore:
    """All rows of the in-memory database; ids come from a counter, so runs are repeatable."""

    businesses: dict[uuid.UUID, BusinessRecord] = field(default_factory=dict)
    merges: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    websites: dict[str, WebsiteState] = field(default_factory=dict)
    contacts: dict[uuid.UUID, dict[ContactKey, StoredContact]] = field(default_factory=dict)
    jobs: dict[uuid.UUID, JobState] = field(default_factory=dict)
    cells: dict[uuid.UUID, list[CellState]] = field(default_factory=dict)
    results: dict[tuple[uuid.UUID, uuid.UUID], ResultState] = field(default_factory=dict)
    scores: dict[tuple[uuid.UUID, str], LeadScore] = field(default_factory=dict)
    _counter: int = 0

    def new_id(self) -> uuid.UUID:
        """A fresh, increasing id."""
        self._counter += 1
        return uuid.UUID(int=self._counter)

    def resolve(self, business_id: uuid.UUID) -> uuid.UUID:
        """The id itself, or the survivor it was merged into."""
        return self.merges.get(business_id, business_id)

    def site_by_id(self, website_id: uuid.UUID) -> WebsiteState | None:
        """The website row with ``website_id``, if any."""
        return next((w for w in self.websites.values() if w.id == website_id), None)
