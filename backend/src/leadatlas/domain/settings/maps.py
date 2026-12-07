"""Maps collection settings (01-contracts.md section 7.2, 02-maps.md section 15)."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, PositiveFloat, PositiveInt, field_validator

FastTransport = Literal["httpx", "in_page", "auto"]
BrowserMode = Literal["headed_offscreen", "headed"]
"""Google is only driven by headed Chrome (spike S3, ADR-0003)."""
ScrollDataSource = Literal["network", "links"]


class MapsSettings(BaseModel):
    """Tunables of the ``maps`` module."""

    maps_fast_enabled: bool = True
    maps_fast_transport: FastTransport = "auto"
    maps_fast_user_agent: str | None = Field(
        default=None,
        min_length=1,
        description="None = the installed Chrome's own user agent, read once at start",
    )
    maps_fast_timeout_s: PositiveFloat = 15.0
    maps_fast_off_after_failures: PositiveInt = 3
    maps_fast_off_s: PositiveFloat = 600.0
    maps_saturation_min_in_cell: int = Field(default=1, ge=0)
    maps_empty_streak_limit: PositiveInt = 5
    maps_force_hl_en: bool = True
    maps_browser_mode: BrowserMode = "headed_offscreen"
    maps_limited_view_min_batch: PositiveInt = 10
    maps_scroll_data_source: ScrollDataSource = "network"
    maps_nav_timeout_s: PositiveFloat = 30.0
    maps_feed_wait_s: PositiveFloat = 15.0
    maps_state_wait_s: PositiveFloat = 15.0
    maps_scroll_max_iterations: PositiveInt = 40
    maps_scroll_time_cap_s: PositiveFloat = 60.0
    maps_scroll_unchanged_limit: PositiveInt = 3
    maps_scroll_settle_ms: PositiveInt = 2500
    maps_place_page_concurrency: PositiveInt = 2
    maps_collect_budget_s: PositiveFloat = 300.0
    maps_context_max_uses: PositiveInt = 50
    maps_context_max_age_s: PositiveFloat = 1800.0
    maps_browser_max_pages: PositiveInt = 200
    maps_detail_timeout_s: PositiveFloat = 10.0
    maps_detail_kill_threshold: PositiveInt = 3
    maps_detail_kill_cooldown_s: PositiveFloat = 120.0
    maps_detail_allow_place_page: bool = True
    maps_detail_preview_enabled: bool = False
    """Off: detail strategy P (the preview-place request) is UNVERIFIED, so it is not used."""
    maps_max_payload_chars: PositiveInt = 8_000_000
    maps_google_origin: str = Field(
        default="https://www.google.com",
        pattern=r"^https?://\S+$",
        description="Scheme and network location Google Maps is reached on; the offline tests "
        "point it at a fake server",
    )

    @field_validator("maps_google_origin")
    @classmethod
    def _bare_origin(cls, value: str) -> str:
        # Every Maps URL is built by appending a path, so the value may carry nothing else.
        parts = urlsplit(value)
        if not parts.hostname or parts.path or parts.query or parts.fragment:
            msg = "must be an origin, scheme://host[:port], without a path, query or fragment"
            raise ValueError(msg)
        return value
