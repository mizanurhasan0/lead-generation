"""Enumerations added for Phase 1 operations: reads, exports, jobs, health (01-contracts.md §2)."""

from enum import StrEnum


class TruncationReason(StrEnum):
    """Why a saturated cell could not be split, so its coverage is capped."""

    MAX_DEPTH = "max_depth"
    MIN_CELL_SIZE = "min_cell_size"
    MAX_CELLS = "max_cells"


class PageKind(StrEnum):
    """Role of a crawled page within its website."""

    HOME = "home"
    CONTACT = "contact"
    ABOUT = "about"
    LEGAL = "legal"
    OTHER = "other"


class LeadSort(StrEnum):
    """Sort order of lead reads."""

    SCORE = "score"
    DISTANCE = "distance"
    RATING = "rating"
    REVIEW_COUNT = "review_count"
    LAST_SEEN = "last_seen"
    NAME = "name"


class ExportStatus(StrEnum):
    """Lifecycle status of a stored export file."""

    PENDING = "pending"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"
    EXPIRED = "expired"


class JobSignalType(StrEnum):
    """Kind of a job progress signal."""

    PROGRESS = "progress"
    CELL = "cell"
    BLOCK = "block"
    STATUS = "status"


class CanaryMode(StrEnum):
    """Which collector a canary run exercises."""

    FAST = "fast"
    BROWSER = "browser"


class CanaryOutcome(StrEnum):
    """Result of one canary run."""

    PASS = "pass"  # noqa: S105 - an outcome name, not a password
    WARN = "warn"
    FAIL = "fail"
    BLOCKED = "blocked"
    ERROR = "error"
    SKIPPED = "skipped"


class DriftSource(StrEnum):
    """Where a parser drift sample was recorded."""

    CANARY = "canary"
    JOB = "job"


class CheckLevel(StrEnum):
    """Outcome of one ``leadatlas doctor`` check (07-export-cli.md §13.1)."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"
