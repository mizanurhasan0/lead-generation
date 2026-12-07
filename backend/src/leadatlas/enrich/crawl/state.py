"""Per-crawl state: limits per mode, budget, attempts and the sticky flags of 04 section 2.3."""

from dataclasses import dataclass, field
from datetime import datetime

from leadatlas.domain import Clock, EnrichMode, FetchResult, FetchStatus, Settings

WALL_CLOCK_RESERVE_S = 2.0
KEY_PAGES_MIN_SCORE = 60
DEEP_MIN_SCORE = 10
KEY_PAGES_BUCKET_CAP = 2
DEEP_BUCKET_CAP = 4
DEEP_UNCAPPED_BELOW = 40
HOMEPAGE_ATTEMPTS = 4
KEY_PAGES_ATTEMPTS = 12
DEEP_ATTEMPTS = 40
PRECEDENCE = (
    FetchStatus.RENDERED, FetchStatus.HTTP, FetchStatus.TOO_LARGE, FetchStatus.BLOCKED,
    FetchStatus.BUDGET_EXHAUSTED, FetchStatus.TIMEOUT, FetchStatus.SSL_ERROR,
    FetchStatus.DNS_ERROR, FetchStatus.NON_HTML, FetchStatus.UNSAFE_TARGET, FetchStatus.ERROR,
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Limits:
    """The per-mode table of 04 section 4.1."""

    max_pages: int
    depth: int
    min_score: int
    attempts: int
    budget_s: float

    @classmethod
    def for_mode(cls, mode: EnrichMode, settings: Settings) -> "Limits":
        """Return the limits of ``mode`` (``HOMEPAGE`` uses the ``key_pages`` budget)."""
        budget = settings.crawl_budget_s
        if mode is EnrichMode.DEEP:
            depth = settings.crawl_deep_max_depth
            return cls(settings.crawl_pages_deep, depth, DEEP_MIN_SCORE, DEEP_ATTEMPTS, budget.deep)
        if mode is EnrichMode.KEY_PAGES:
            return cls(
                settings.crawl_pages_key,
                1,
                KEY_PAGES_MIN_SCORE,
                KEY_PAGES_ATTEMPTS,
                budget.key_pages,
            )
        return cls(1, 0, KEY_PAGES_MIN_SCORE, HOMEPAGE_ATTEMPTS, budget.key_pages)

    def bucket_cap(self, mode: EnrichMode, bucket: int) -> int | None:
        """Return how many pages one bucket may use, or ``None`` for no cap."""
        if mode is EnrichMode.DEEP:
            return None if bucket < DEEP_UNCAPPED_BELOW else DEEP_BUCKET_CAP
        return KEY_PAGES_BUCKET_CAP


@dataclass(slots=True)
class CrawlRun:
    """Mutable state of one ``crawl`` call; updated only in queue order (deterministic)."""

    mode: EnrichMode
    limits: Limits
    clock: Clock
    started: datetime
    input_domain: str
    site_domain: str = ""
    outcomes: list[tuple[FetchStatus, str | None]] = field(default_factory=list)
    attempts: int = 0
    consecutive_failures: int = 0
    forbidden: int = 0
    site_blocked: str | None = None
    site_csr: bool = False
    render_useless: bool = False
    renders: int = 0
    stop_error: str | None = None
    pages_crawled: int = 0
    seen: set[str] = field(default_factory=set)

    def remaining(self) -> float:
        """Return the seconds left of the wall-clock budget."""
        return self.limits.budget_s - (self.clock.now() - self.started).total_seconds()

    def record(self, status: FetchStatus, error: str | None) -> None:
        """Count one attempt and remember its outcome for 11.2."""
        self.attempts += 1
        self.outcomes.append((status, error))

    def stop(self, error: str | None) -> None:
        """Stop the crawl; the first stop reason wins."""
        if self.stop_error is None:
            self.stop_error = error or ""

    @property
    def stopped(self) -> bool:
        """Return whether a stop condition fired."""
        return self.stop_error is not None or self.site_blocked is not None

    def note_block(self, result: FetchResult, *, homepage: bool) -> None:
        """Apply the ``site_blocked`` rules of 2.3 to one result."""
        if result.status is not FetchStatus.BLOCKED or result.error is None:
            return
        if result.error == "blocked: http 403":
            self.forbidden += 1
            if not homepage and self.forbidden < 2:  # noqa: PLR2004 - "the second 403"
                return
        if self.site_blocked is None:
            self.site_blocked = result.error

    def best_outcome(self) -> tuple[FetchStatus, str | None]:
        """Return the winning status of 11.2 and the error of its first attempt."""
        for status in PRECEDENCE:
            for seen, error in self.outcomes:
                if seen is status:
                    return status, error
        return FetchStatus.BUDGET_EXHAUSTED, "budget: wall clock"
