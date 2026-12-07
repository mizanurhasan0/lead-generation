"""Plan estimate figures and warnings (03 A7)."""

import pytest

from leadatlas.coverage import CoverageSettings, QuadGridPlanner
from leadatlas.coverage.geo import KM_PER_DEG_LAT
from leadatlas.domain import (
    BBox,
    BBoxLocation,
    CollectMode,
    EnrichMode,
    EnrichSeconds,
    FloatRange,
    GeoArea,
    GridOptions,
    IntRange,
    JobSpec,
)
from tests.unit.coverage.strategies import area_of

EXAMPLE = area_of(BBox(min_lat=23.70, min_lng=90.33, max_lat=23.90, max_lng=90.51))
CODES = (
    "very_large_area",
    "cell_cap_hit",
    "no_split_headroom",
    "large_job_no_proxies",
    "may_exceed_max_duration",
)


def spec(area: GeoArea = EXAMPLE, **overrides: object) -> JobSpec:
    fields: dict[str, object] = {
        "name": "estimate",
        "keywords": ("dentist",),
        "location": BBoxLocation(bbox=area.bbox),
        "collect_mode": CollectMode.HYBRID,
        "enrich_mode": EnrichMode.KEY_PAGES,
        "max_duration_s": 100_000,
    }
    return JobSpec.model_validate({**fields, **overrides})


def planner(*, proxies: bool = True, **settings: object) -> QuadGridPlanner:
    return QuadGridPlanner(CoverageSettings(**settings), lambda: proxies)  # type: ignore[arg-type]  # test-only overrides


def codes(warnings: tuple[str, ...]) -> list[str]:
    return [w.split(":", 1)[0] for w in warnings]


def test_estimate_example() -> None:
    hybrid = planner().estimate(EXAMPLE, spec())
    assert (hybrid.cells, hybrid.searches) == (9, 9)
    assert (hybrid.est_duration_s_low, hybrid.est_duration_s_high) == (71, 1418)
    fast = planner().estimate(
        EXAMPLE, spec(collect_mode=CollectMode.FAST, enrich_mode=EnrichMode.OFF)
    )
    assert (fast.est_duration_s_low, fast.est_duration_s_high) == (27, 486)
    assert hybrid.warnings == fast.warnings == ()


def test_estimate_uses_browser_seconds_and_keywords() -> None:
    est = planner().estimate(
        EXAMPLE,
        spec(
            keywords=("dentist", "clinic"),
            collect_mode=CollectMode.DETAILED,
            enrich_mode=EnrichMode.OFF,
        ),
    )
    assert est.searches == 18
    assert (est.est_duration_s_low, est.est_duration_s_high) == (18 * 12, 54 * 36)


@pytest.mark.parametrize(
    ("mode", "low", "high"),
    [
        (EnrichMode.HOMEPAGE, 27 + 135 * 0.6 * 2 / 16, 486 + 1620 * 0.6 * 2 / 16),
        (EnrichMode.DEEP, 27 + 135 * 0.6 * 15 / 16, 486 + 1620 * 0.6 * 15 / 16),
    ],
)
def test_estimate_enrich_modes(mode: EnrichMode, low: float, high: float) -> None:
    est = planner().estimate(EXAMPLE, spec(collect_mode=CollectMode.FAST, enrich_mode=mode))
    assert est.est_duration_s_low == -(-low // 1)
    assert est.est_duration_s_high == -(-high // 1)


def test_estimate_caps_places_by_max_results() -> None:
    est = planner().estimate(EXAMPLE, spec(max_results=10))
    # places capped at 10: detail 10*0.2*0.5 = 1 and 10*0.7*0.5 = 3.5; enrich 10*0.6*6/16 = 2.25
    assert est.est_duration_s_low == 27 + 1 + 3  # ceil(27 + 1 + 2.25)
    assert est.est_duration_s_high == 486 + 6  # ceil(486 + 3.5 + 2.25)


def test_estimate_reads_every_tunable() -> None:
    custom = planner(
        est_search_s_fast=FloatRange(min=1.0, max=2.0),
        est_places_per_search=IntRange(min=10, max=10),
        est_detail_fraction=FloatRange(min=0.0, max=0.0),
        est_detail_s_per_place=1.0,
        est_split_factor_high=1.0,
        est_site_fraction=0.5,
        est_site_s=EnrichSeconds(homepage=1.0, key_pages=8.0, deep=9.0),
        site_concurrency=4,
    )
    est = custom.estimate(EXAMPLE, spec())
    # 9 searches each way; enrich 90 places * 0.5 * 8 / 4 = 90 s
    assert (est.est_duration_s_low, est.est_duration_s_high) == (9 + 90, 18 + 90)


def _square(side_km: float) -> GeoArea:
    half = side_km / KM_PER_DEG_LAT / 2
    return area_of(BBox(min_lat=-half, min_lng=-half, max_lat=half, max_lng=half))


@pytest.mark.parametrize(
    ("area", "overrides", "proxies", "expected"),
    [
        (EXAMPLE, {}, True, []),
        (
            _square(167.0),
            {"collect_mode": CollectMode.FAST, "enrich_mode": EnrichMode.OFF},
            True,
            ["very_large_area"],
        ),
        (EXAMPLE, {"grid": GridOptions(max_cells=18)}, True, []),
        (EXAMPLE, {"grid": GridOptions(max_cells=17)}, True, ["no_split_headroom"]),
        (EXAMPLE, {"grid": GridOptions(max_cells=4)}, True, ["cell_cap_hit", "no_split_headroom"]),
        (EXAMPLE, {"keywords": ("a1", "b2")}, False, ["large_job_no_proxies"]),
        (EXAMPLE, {"keywords": ("a1", "b2")}, True, []),
        (EXAMPLE, {}, False, []),
        (EXAMPLE, {"max_duration_s": 1418}, True, []),
        (EXAMPLE, {"max_duration_s": 1417}, True, ["may_exceed_max_duration"]),
    ],
)
def test_estimate_warnings(
    area: GeoArea, overrides: dict[str, object], proxies: bool, expected: list[str]
) -> None:
    est = planner(proxies=proxies).estimate(area, spec(area, **overrides))
    assert codes(est.warnings) == expected
    assert [c for c in CODES if c in expected] == expected  # documented order


def test_warning_thresholds_are_settings() -> None:
    est = planner(proxies=False, warn_searches_without_proxy=27).estimate(EXAMPLE, spec())
    assert codes(est.warnings) == ["large_job_no_proxies"]
    assert "9 to 27 searches" in est.warnings[0]
    small_warn = planner(coverage_warn_area_km2=100.0).estimate(EXAMPLE, spec())
    assert codes(small_warn.warnings) == ["very_large_area"]
    assert "about 408 km²" in small_warn.warnings[0]


def test_cell_cap_message_names_both_sizes() -> None:
    est = planner().estimate(EXAMPLE, spec(grid=GridOptions(max_cells=4)))
    assert est.cells <= 4
    assert "Cells grew from 7.42 km to" in est.warnings[0]
