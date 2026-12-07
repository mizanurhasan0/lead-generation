"""``MapsTuning``: every tunable the collectors read, with its default (02-maps.md section 15).

Built from ``Settings`` in ``bootstrap.py`` (``MapsTuning.from_settings``). Fixed numbers that
the spec states but that are not settings are the named constants below, each with its source.
"""

from dataclasses import dataclass
from typing import Literal

from leadatlas.domain import Settings

FastTransportName = Literal["httpx", "in_page", "auto"]
BrowserModeName = Literal["headed_offscreen", "headed"]
ScrollDataSourceName = Literal["network", "links"]

# ---------------------------------------------------------------- fixed numbers from 02-maps.md

TRANSPORT_RETRY_WAITS_S = (2.0, 4.0)
"""02 §3.3 / §6.2: waits before the two retries of a transport error or 5xx."""
RETRY_JITTER = 0.25
"""02 §3.3: each retry wait varies by +-25 % (from ``Rng``)."""
CONNECT_TIMEOUT_S = 5.0
"""02 §3.3: connect timeout of one fast request."""
MAX_SAME_SITE_HOPS = 2
"""02 §3.2: manual same-site redirect hops of the httpx transport."""
CLEAN_EMPTY_MAX_CHARS = 20_000
"""02 §8.4: a recognised empty search response is at most this long (S1 saw ~1.8 KB)."""
BLOCK_SCAN_CHARS = 200_000
"""02 §8: only this many leading characters of a body are scanned for block markers."""
SIGNAL_DETAIL_MAX_CHARS = 200
"""02 §8.5: a block ``detail`` is a short machine string."""
EMPTY_GUARD_GOOD_MIN = 5
"""02 §8.4: a page 0 with at least this many records becomes the control query."""
CONSENT_LEAVE_WAIT_S = 10.0
"""02 §7: after the click the page must leave the consent host within this time."""
CONSENT_POLL_S = 0.25
"""Poll interval while waiting for the page to leave the consent host."""
FEED_POLL_S = 0.15
"""02 §4.2 step 5: feed / redirect poll interval."""
FEED_BLOCK_CHECK_S = 1.0
"""02 §4.2 step 5: block markers are checked this often while waiting for the feed."""
STATE_POLL_S = 0.2
"""02 §4.5: state blob poll interval."""
SCROLL_SETTLE_POLL_S = 0.25
"""02 §4.3 step 2."""
SCROLL_BACKOFF_START_S = 0.5
SCROLL_BACKOFF_FACTOR = 1.5
SCROLL_BACKOFF_MAX_S = 2.0
"""02 §4.3 step 4: extra wait after a scroll that did not grow the feed."""
NO_NEW_BATCHES = 3
NO_NEW_MIN_NEW = 2
"""02 §4.3 step 5 (H): 3 consecutive captured batches adding fewer than 2 new places."""
FEED_WITHOUT_CARDS_ITERATIONS = 3
"""02 §4.3 step 8."""
INFLIGHT_WAIT_S = 3.0
"""02 §4.4 branch N step 4."""
IN_PAGE_EVALUATE_MARGIN_S = 1.0
"""The in-page fetch's own timeout stays this far below the evaluate cap of the Playwright
adapter, so a slow answer is reported by the page as a timeout and not lost by Python."""
FORMAT_CHANGED_SWITCH_S = 3600.0
"""02 §5 step 2: how long hybrid skips fast after ``FormatChanged``."""
DETAIL_KILL_COOLDOWN_CAP_S = 960.0
"""02 §6.4: the doubling cooldown of the detail kill switch is capped here."""
DETAIL_MATCH_MAX_M = 150.0
"""02 §6.3: name corroboration needs both records within this distance."""
COORD_DECIMALS = 7
"""02 §4.1: centre coordinates in the browser URL."""
VIEWPORT = (1280, 900)
"""02 §4.6: browser context viewport."""
OFFSCREEN_ARGS = ("--window-position=-2400,-2400", "--window-size=1280,900")
"""02 §9 / ADR-0003: launch arguments of ``headed_offscreen``."""


@dataclass(frozen=True, slots=True)
class MapsTuning:
    """Settings of the ``maps`` module, frozen; defaults equal the ``Settings`` defaults."""

    fast_enabled: bool = True
    fast_transport: FastTransportName = "auto"
    fast_user_agent: str | None = None
    fast_timeout_s: float = 15.0
    fast_off_after_failures: int = 3
    fast_off_s: float = 600.0
    fast_page_size: int = 20
    fast_max_pages: int = 10
    saturation_min_in_cell: int = 1
    empty_streak_limit: int = 5
    force_hl_en: bool = True
    browser_mode: BrowserModeName = "headed_offscreen"
    limited_view_min_batch: int = 10
    scroll_data_source: ScrollDataSourceName = "network"
    nav_timeout_s: float = 30.0
    feed_wait_s: float = 15.0
    state_wait_s: float = 15.0
    scroll_max_iterations: int = 40
    scroll_time_cap_s: float = 60.0
    scroll_unchanged_limit: int = 3
    scroll_settle_ms: int = 2500
    place_page_concurrency: int = 2
    collect_budget_s: float = 300.0
    search_concurrency: int = 1
    context_max_uses: int = 50
    context_max_age_s: float = 1800.0
    browser_max_pages: int = 200
    detail_timeout_s: float = 10.0
    detail_kill_threshold: int = 3
    detail_kill_cooldown_s: float = 120.0
    detail_allow_place_page: bool = True
    detail_jitter_ms: tuple[int, int] = (50, 150)
    detail_preview_enabled: bool = False
    """``maps_detail_preview_enabled``: strategy P (02 §6.1) is UNVERIFIED (decisions-phase1
    section 11), so it is off unless the setting turns it on."""
    max_payload_chars: int = 8_000_000

    @classmethod
    def from_settings(cls, s: Settings) -> "MapsTuning":
        """Read every value from ``s`` (the ``maps_*`` group plus the core Google values)."""
        return cls(
            fast_enabled=s.maps_fast_enabled,
            fast_transport=s.maps_fast_transport,
            fast_user_agent=s.maps_fast_user_agent,
            fast_timeout_s=s.maps_fast_timeout_s,
            fast_off_after_failures=s.maps_fast_off_after_failures,
            fast_off_s=s.maps_fast_off_s,
            fast_page_size=s.fast_page_size,
            fast_max_pages=s.fast_max_pages,
            saturation_min_in_cell=s.maps_saturation_min_in_cell,
            empty_streak_limit=s.maps_empty_streak_limit,
            force_hl_en=s.maps_force_hl_en,
            browser_mode=s.maps_browser_mode,
            limited_view_min_batch=s.maps_limited_view_min_batch,
            scroll_data_source=s.maps_scroll_data_source,
            nav_timeout_s=s.maps_nav_timeout_s,
            feed_wait_s=s.maps_feed_wait_s,
            state_wait_s=s.maps_state_wait_s,
            scroll_max_iterations=s.maps_scroll_max_iterations,
            scroll_time_cap_s=s.maps_scroll_time_cap_s,
            scroll_unchanged_limit=s.maps_scroll_unchanged_limit,
            scroll_settle_ms=s.maps_scroll_settle_ms,
            place_page_concurrency=s.maps_place_page_concurrency,
            collect_budget_s=s.maps_collect_budget_s,
            search_concurrency=s.google_search_concurrency,
            context_max_uses=s.maps_context_max_uses,
            context_max_age_s=s.maps_context_max_age_s,
            browser_max_pages=s.maps_browser_max_pages,
            detail_timeout_s=s.maps_detail_timeout_s,
            detail_kill_threshold=s.maps_detail_kill_threshold,
            detail_kill_cooldown_s=s.maps_detail_kill_cooldown_s,
            detail_allow_place_page=s.maps_detail_allow_place_page,
            detail_jitter_ms=(s.google_detail_jitter_ms.min, s.google_detail_jitter_ms.max),
            detail_preview_enabled=s.maps_detail_preview_enabled,
            max_payload_chars=s.maps_max_payload_chars,
        )

    def effective_language(self, requested: str) -> tuple[str, tuple[str, ...]]:
        """The ``hl`` to send and the warnings it causes (02 §4.1)."""
        if not self.force_hl_en:
            return requested, ()
        return "en", (() if requested == "en" else ("language_forced:en",))
