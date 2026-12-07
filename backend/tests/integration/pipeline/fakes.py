"""Pipeline-test doubles not in ``tests/fakes``: scripted collector with delays and exceptions,
3 x 3 planner, scorer, phone normaliser, coverage functions (06 C2)."""

import asyncio
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from leadatlas.domain import (
    BBox,
    BlockKind,
    BlockSignal,
    Cell,
    CellId,
    CellQuery,
    Clock,
    CollectMode,
    CollectResult,
    GeoArea,
    GeoPoint,
    GridOptions,
    JobSpec,
    LeadScore,
    LeadView,
    PhoneLineType,
    PhoneNumber,
    Place,
    PlanEstimate,
    ScoreProfile,
)
from tests.fakes.factories import make_place

METERS_PER_DEGREE = 111_320.0


@dataclass(frozen=True, slots=True)
class Delay:
    """A step that waits ``seconds`` on the clock, then returns or raises ``then``."""

    seconds: float
    then: "Step"


type Step = CollectResult | BaseException | Delay
type DefaultScript = Callable[[CellQuery], CollectResult]


@dataclass(frozen=True, slots=True)
class CollectCall:
    """One ``collect`` call as the collector saw it."""

    cell_id: str
    keyword: str
    max_results: int | None
    at: datetime


def places_for(cell: Cell, count: int, *, prefix: str = "P", **fields: object) -> tuple[Place, ...]:
    """``count`` distinct places located at the cell centre."""
    base: dict[str, object] = {"location": cell.center, "primary_category": "Dentist"}
    base.update(fields)
    return tuple(
        make_place(f"{prefix}-{cell.id}-{i}", name=f"Biz {cell.id} {i}", **base)
        for i in range(count)
    )


def clean(*places: Place, saturated: bool = False) -> CollectResult:
    """A clean result."""
    return CollectResult(places=places, saturated=saturated, pages_fetched=1, block=None)


def blocked(at: datetime, *places: Place, kind: BlockKind = BlockKind.CAPTCHA) -> CollectResult:
    """A blocked result against ``google.search`` (keeping ``places``)."""
    block = BlockSignal(kind=kind, target="google.search", detail=None, observed_at=at)
    return CollectResult(places=places, saturated=False, pages_fetched=1, block=block)


class ScriptCollector:
    """``PlaceCollector`` with a script per cell id: a list of steps consumed per call.

    The last step repeats. Unscripted cells use ``default`` (no places by default). Records
    every call with the clock time and the cells whose call was cancelled.
    """

    def __init__(
        self,
        clock: Clock,
        script: Mapping[str, Sequence[Step]] | None = None,
        *,
        default: DefaultScript | None = None,
        mode: CollectMode = CollectMode.FAST,
    ) -> None:
        self.mode = mode
        self._clock = clock
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self._default = default or (lambda _q: clean())
        self._index: dict[str, int] = {}
        self.calls: list[CollectCall] = []
        self.cancelled: list[str] = []

    def calls_for(self, cell_id: str) -> list[CollectCall]:
        """Calls made for ``cell_id``."""
        return [c for c in self.calls if c.cell_id == cell_id]

    async def collect(self, query: CellQuery) -> CollectResult:
        """Run the next scripted step of ``query.cell.id``."""
        cell_id = str(query.cell.id)
        now = self._clock.now()
        self.calls.append(CollectCall(cell_id, query.keyword, query.max_results, now))
        steps = self.script.get(cell_id)
        if not steps:
            return self._default(query)
        index = self._index.get(cell_id, 0)
        self._index[cell_id] = index + 1
        step: Step = steps[min(index, len(steps) - 1)]
        while isinstance(step, Delay):
            try:
                await self._clock.sleep(step.seconds)
            except asyncio.CancelledError:
                self.cancelled.append(cell_id)
                raise
            step = step.then
        if isinstance(step, BaseException):
            raise step
        return step


@dataclass(slots=True)
class FakePlanner:
    """3 x 3 grid ``c0`` .. ``c8``; children ``<id>.0`` .. ``<id>.3`` one level deeper."""

    unsplittable: set[str] = field(default_factory=set)
    raise_on_plan: Exception | None = None

    def initial_cells(self, area: GeoArea, options: GridOptions) -> tuple[Cell, ...]:
        """Nine equal cells over the area box."""
        del options
        if self.raise_on_plan is not None:
            raise self.raise_on_plan
        box = area.bbox
        dlat, dlng = (box.max_lat - box.min_lat) / 3, (box.max_lng - box.min_lng) / 3
        cells = []
        for row in range(3):
            for col in range(3):
                sub = BBox(
                    min_lat=box.min_lat + row * dlat,
                    min_lng=box.min_lng + col * dlng,
                    max_lat=box.min_lat + (row + 1) * dlat,
                    max_lng=box.min_lng + (col + 1) * dlng,
                )
                cells.append(_cell(f"c{row * 3 + col}", sub, 0, None))
        return tuple(cells)

    def split(self, cell: Cell) -> tuple[Cell, ...]:
        """Four quadrant children."""
        b, mid = cell.bbox, cell.center
        quads = (
            (b.min_lat, b.min_lng, mid.lat, mid.lng),
            (b.min_lat, mid.lng, mid.lat, b.max_lng),
            (mid.lat, b.min_lng, b.max_lat, mid.lng),
            (mid.lat, mid.lng, b.max_lat, b.max_lng),
        )
        return tuple(
            _cell(
                f"{cell.id}.{i}",
                BBox(min_lat=a, min_lng=c, max_lat=d, max_lng=e),
                cell.depth + 1,
                cell.id,
            )
            for i, (a, c, d, e) in enumerate(quads)
        )

    def can_split(self, cell: Cell, options: GridOptions) -> bool:
        """Below ``max_depth`` and not marked unsplittable (stands in for the size floor)."""
        return cell.depth < options.max_depth and str(cell.id) not in self.unsplittable

    def estimate(self, area: GeoArea, spec: JobSpec) -> PlanEstimate:
        """Nine cells per keyword."""
        del area
        return PlanEstimate(
            cells=9, searches=9 * len(spec.keywords), est_duration_s_low=10, est_duration_s_high=20
        )


def _cell(cell_id: str, bbox: BBox, depth: int, parent: CellId | None) -> Cell:
    return Cell(
        id=CellId(cell_id), bbox=bbox, center=bbox.center(), zoom=14, depth=depth, parent_id=parent
    )


class FakeScorer:
    """Scores every lead 50 under any profile; records the profiles it was built with."""

    def __init__(self, custom: Sequence[ScoreProfile] = ()) -> None:
        self.custom = tuple(custom)
        self.scored: list[tuple[LeadView, str]] = []

    def score(self, lead: LeadView, profile: str) -> LeadScore:
        """A fixed score."""
        self.scored.append((lead, profile))
        return LeadScore(total=50, profile=profile, parts=())

    def profile_names(self) -> tuple[str, ...]:
        """The built-in name plus custom ones."""
        return ("default", *(p.name for p in self.custom))

    def with_custom(self, profiles: Sequence[ScoreProfile]) -> "FakeScorer":
        """Return self with ``custom`` replaced (keeps the recorded calls in one place)."""
        self.custom = tuple(profiles)
        return self


class FakePhones:
    """Every raw value with digits becomes ``+880<digits>`` (enough for the pipeline)."""

    def normalize(self, raw: str, default_region: str | None) -> PhoneNumber | None:
        """A deterministic number, or ``None`` without digits."""
        digits = "".join(c for c in raw if c.isdigit())
        if len(digits) < 6:
            return None
        return PhoneNumber(
            e164=f"+880{digits[-10:]}",
            national=raw,
            country_code=default_region or "BD",
            line_type=PhoneLineType.MOBILE,
            is_valid=True,
        )


def distance_m(area: GeoArea, point: GeoPoint | None) -> float | None:
    """Planar approximation of the distance from the area centre."""
    if point is None:
        return None
    c = area.center
    return math.hypot(point.lat - c.lat, point.lng - c.lng) * METERS_PER_DEGREE


def in_area(area: GeoArea, point: GeoPoint | None, *, strict_clip: bool) -> bool:
    """Unknown points and non-strict jobs count as inside; otherwise the box decides."""
    if point is None or not strict_clip:
        return True
    return area.bbox.contains(point)
