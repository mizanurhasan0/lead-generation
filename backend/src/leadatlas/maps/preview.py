"""``PreviewPb``: the ``pb`` of the preview-place request (detail strategy P, 02 §6.1).

UNVERIFIED: the preview request was not captured in Phase 0 (decisions-phase1 §11, W1-9 deferred
``PreviewPb``). The template below holds only the named inputs 02 §6.1 lists, in our own layout;
it is a placeholder until a spike records the real template from our own Chrome session.
Strategy P is therefore off by default (setting ``maps_detail_preview_enabled``).
"""

from dataclasses import dataclass

from leadatlas.domain import GeoPoint
from leadatlas.maps.pb import camera_distance_m, fixed_point

PREVIEW_PATH = "/maps/preview/place"
PREVIEW_ZOOM = 17
"""Camera zoom of the preview request (UNVERIFIED placeholder)."""


@dataclass(frozen=True, slots=True)
class PreviewPb:
    """Named inputs of one preview request; ``data_id`` is required, the rest optional."""

    data_id: str
    center: GeoPoint | None = None
    place_id: str | None = None

    def render(self) -> str:
        """The ``pb`` query value (UNVERIFIED layout, see the module docstring)."""
        text = f"!1m1!1s{self.data_id}"
        if self.center is not None:
            distance = camera_distance_m(self.center.lat, PREVIEW_ZOOM)
            text += (
                f"!3m3!1d{fixed_point(distance)}!2d{fixed_point(self.center.lng)}"
                f"!3d{fixed_point(self.center.lat)}"
            )
        if self.place_id is not None:
            text += f"!19s{self.place_id}"
        return text
