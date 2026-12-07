"""The crawl queue: score order, first-seen ties, per-bucket caps (04-enrich.md section 4.5)."""

import heapq
from itertools import count

from leadatlas.domain import EnrichMode
from leadatlas.enrich.crawl.links import Link
from leadatlas.enrich.crawl.state import Limits

MANDATORY_BUCKETS = (100, 90)


class LinkQueue:
    """Links waiting to be fetched; a dedup key enters at most once per crawl."""

    def __init__(self, mode: EnrichMode, limits: Limits, seen: set[str]) -> None:
        self._mode = mode
        self._limits = limits
        self._seen = seen
        self._heap: list[tuple[int, int, Link]] = []
        self._order = count()
        self._taken: dict[int, int] = {}
        self.queued: set[str] = set()

    def push(self, link: Link) -> bool:
        """Queue ``link`` unless it scores too low, was seen, or is already queued."""
        if link.score < self._limits.min_score or link.key in self._seen or link.key in self.queued:
            return False
        self.queued.add(link.key)
        heapq.heappush(self._heap, (-link.score, next(self._order), link))
        return True

    def pop(self) -> Link | None:
        """Return the best link whose bucket still has room; capped links are dropped."""
        while self._heap:
            _score, _order, link = heapq.heappop(self._heap)
            self.queued.discard(link.key)
            if link.key in self._seen:
                continue
            cap = self._limits.bucket_cap(self._mode, link.bucket)
            if cap is not None and self._taken.get(link.bucket, 0) >= cap:
                continue
            self._taken[link.bucket] = self._taken.get(link.bucket, 0) + 1
            return link
        return None

    def best_of(self, bucket: int) -> Link | None:
        """Return the first queued link of ``bucket`` in queue order."""
        candidates = sorted(entry for entry in self._heap if entry[2].bucket == bucket)
        return candidates[0][2] if candidates else None

    def has_bucket_at_least(self, bucket: int) -> bool:
        """Return whether any queued link has a bucket of at least ``bucket``."""
        return any(entry[2].bucket >= bucket for entry in self._heap)

    def __len__(self) -> int:
        return len(self._heap)
