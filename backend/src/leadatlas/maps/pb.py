"""The fast-search ``pb`` parameter (02-maps.md section 3.1, ADR-0001, spike S1).

``pb`` is a ``!``-delimited positional string of ``<field><type><value>`` tokens, where
``m<n>`` opens a message holding the next ``n`` tokens. We do not model it: one template
pinned from our own Chrome session (spike S1, 2026-11-27) is filled at named slots. The
session blocks 22 (event ids) and 50 (echoed filter chips with click tokens) are left
out; S1 showed they are not needed. Block 24 (field mask) is required for any records,
block 34 selects the ``root[64]`` layout. Block 12's experiment flags drift between
sessions; the canary guards the template.
"""

import math
from dataclasses import dataclass
from decimal import Decimal

from leadatlas.domain import GeoPoint
from leadatlas.domain.models.geo import MAX_ZOOM, MIN_ZOOM

CAMERA_DISTANCE_AT_Z14_M = 27567.54547138515
"""S1: camera distance the browser sent for Austin at zoom 14 (``4m8!1m3!1d``)."""
CALIBRATION_LAT = 30.2672
"""Latitude of that observation; the formula reproduced the Dhaka value exactly."""
REFERENCE_ZOOM = 14
DEFAULT_VIEWPORT_PX = (1024, 768)
MAX_PAGE_SIZE = 100

_FIELD_OF_VIEW = "!4f13.1"
_FLAGS_AFTER_PAGING = (
    "!10b1"
    "!12m60!1m5!18b1!30b1!31m1!1b1!34e1!2m4!5m1!6e2!20e3!39b1!6m31!32i1!49b1!63m0!66b1!85b1"
    "!114b1!149b1!206b1!209b1!212b1!215b1!216b1!222b1!223b1!234b1!235b1!246b1!253b1!260b1"
    "!262b1!266b1!270b1!271b1!273b1!281b1!294b1!300b1!301b1!302i300!303i100!327m0!10b1!12b1"
    "!13b1!14b1!16b1!17m1!3e1!20m3!5e2!6b1!14b1!46m1!1b0!96b1!97m1!2b1!99b1"
    "!19m4!2m3!1i360!2i120!4i8"
    "!20m65!2m2!1i203!2i100!3m2!2i4!5b1!6m6!1m2!1i86!2i86!1m2!1i408!2i240!7m33!1m3!1e1!2b0"
    "!3e3!1m3!1e2!2b1!3e2!1m3!1e2!2b0!3e3!1m3!1e8!2b0!3e3!1m3!1e10!2b0!3e3!1m3!1e10!2b1!3e2"
    "!1m3!1e10!2b0!3e4!1m3!1e9!2b1!3e2!2b1!9b0!15m16!1m7!1m2!1m1!1e2!2m2!1i195!2i195!3i20"
    "!1m7!1m2!1m1!1e2!2m2!1i195!2i195!3i20"
    "!24m108!1m25!13m9!2b1!3b1!4b1!6i1!8b1!9b1!14b1!20b1!25b1!18m14!3b1!4b1!5b1!6b1!13b1"
    "!14b1!17b1!21b1!22b1!32b1!33m1!1b1!34b1!36e2!10m1!8e3!11m1!3e1!17b1!20m2!1e3!1e6!24b1"
    "!25b1!26b1!27b1!29b1!30m1!2b1!36b1!37b1!39m3!2m2!2i1!3i1!43b1!52b1!54m1!1b1!55b1!56m1"
    "!1b1!61m2!1m1!1e1!65m5!3m4!1m3!1m2!1i224!2i298!72m22!1m8!2b1!5b1!7b1!12m4!1b1!2b1!4m1"
    "!1e1!4b1!8m10!1m6!4m1!1e1!4m1!1e3!4m1!1e4"
    "!3sother_user_google_review_posts__and__hotel_and_vr_partner_review_posts!6m1!1e1!9b1"
    "!89b1!90m2!1m1!1e2!98m4!1b1!2b1!3b1!6b0!103b1!113b1!114m3!1b1!2m1!1b1!117b1!122m1!1b1"
    "!126b1!127b1!128m1!1b1"
    "!26m4!2m3!1i80!2i92!4i8"
    "!30m28!1m6!1m2!1i0!2i0!2m2!1i530!2i768!1m6!1m2!1i974!2i0!2m2!1i1024!2i768!1m6!1m2!1i0"
    "!2i0!2m2!1i1024!2i20!1m6!1m2!1i0!2i748!2m2!1i1024!2i768"
    "!34m19!2b1!3b1!4b1!6b1!8m6!1b1!3b1!4b1!5b1!6b1!7b1!9b1!12b1!14b1!20b1!23b1!25b1!26b1"
    "!31b1"
    "!37m1!1e81!42b1!46m1!1e9!47m0!49m10!3b1!6m2!1b1!2b1!7m2!1e3!2b1!8b1!9b1!10e2"
    "!59BQ2dBd0Fn!61b1!67m5!7b1!10b1!14b1!15m1!1b0!69i805!77b1"
)
"""Every block after the paging fields, as pinned in S1 (blocks 22 and 50 removed)."""


def fixed_point(value: float) -> str:
    """The shortest round-trip digits of ``value`` without an exponent (``5e-05`` -> ``0.00005``).

    For ordinary values this equals ``repr``, which is what the browser sent in S1.
    """
    text = repr(float(value))
    if "e" not in text and "E" not in text:
        return text
    return format(Decimal(text), "f")


def camera_distance_m(lat: float, zoom: int) -> float:
    """Camera distance for a centre latitude and zoom level (S1, reproduces the browser)."""
    scale = math.cos(math.radians(lat)) / math.cos(math.radians(CALIBRATION_LAT))
    return CAMERA_DISTANCE_AT_Z14_M * scale * 2.0 ** (REFERENCE_ZOOM - zoom)


@dataclass(frozen=True, slots=True)
class SearchPb:
    """Named inputs of one fast-search page request.

    ``offset`` is the index of the first result (``page_index * page_size``); it is left
    out of the string for the first page, as the browser does.
    """

    center: GeoPoint
    zoom: int
    page_size: int
    offset: int
    viewport_px: tuple[int, int] = DEFAULT_VIEWPORT_PX

    def __post_init__(self) -> None:
        if not MIN_ZOOM <= self.zoom <= MAX_ZOOM:
            msg = f"zoom must be in {MIN_ZOOM}..{MAX_ZOOM}, got {self.zoom}"
            raise ValueError(msg)
        if not 1 <= self.page_size <= MAX_PAGE_SIZE:
            msg = f"page_size must be in 1..{MAX_PAGE_SIZE}, got {self.page_size}"
            raise ValueError(msg)
        if self.offset < 0:
            msg = f"offset must not be negative, got {self.offset}"
            raise ValueError(msg)
        width, height = self.viewport_px
        if width < 1 or height < 1:
            msg = f"viewport must be positive, got {self.viewport_px}"
            raise ValueError(msg)

    def render(self) -> str:
        """The ``pb`` query value."""
        width, height = self.viewport_px
        distance = camera_distance_m(self.center.lat, self.zoom)
        camera = (
            f"!4m8!1m3!1d{fixed_point(distance)}!2d{fixed_point(self.center.lng)}"
            f"!3d{fixed_point(self.center.lat)}"
            f"!3m2!1i{width}!2i{height}{_FIELD_OF_VIEW}"
        )
        paging = f"!7i{self.page_size}" + (f"!8i{self.offset}" if self.offset else "")
        return camera + paging + _FLAGS_AFTER_PAGING
