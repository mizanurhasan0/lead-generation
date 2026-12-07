"""Plan estimate shown before a job starts (03-coverage-scoring.md A7).

The figures are planning numbers, not bounds. Warnings are ``"<code>: <message>"`` strings; the
codes are stable so the UI can key on them.
"""

import math
from dataclasses import dataclass

from leadatlas.coverage.config import CoverageSettings
from leadatlas.coverage.geo import area_km2
from leadatlas.domain import CollectMode, EnrichMode, GeoArea, JobSpec, PlanEstimate

WARN_VERY_LARGE_AREA = "very_large_area"
WARN_CELL_CAP_HIT = "cell_cap_hit"
WARN_NO_SPLIT_HEADROOM = "no_split_headroom"
WARN_LARGE_JOB_NO_PROXIES = "large_job_no_proxies"
WARN_MAY_EXCEED_MAX_DURATION = "may_exceed_max_duration"
SPLIT_HEADROOM_SHARE = 2
"""Warn when initial cells use more than 1/2 of the cell budget."""


@dataclass(frozen=True, slots=True)
class _Bounds:
    low: float
    high: float


def _site_seconds(settings: CoverageSettings, mode: EnrichMode) -> float:
    per_mode = settings.est_site_s
    seconds = {
        EnrichMode.OFF: 0.0,
        EnrichMode.HOMEPAGE: per_mode.homepage,
        EnrichMode.KEY_PAGES: per_mode.key_pages,
        EnrichMode.DEEP: per_mode.deep,
    }
    return seconds[mode]


def _cap(places: float, max_results: int | None) -> float:
    return places if max_results is None else min(places, float(max_results))


def _km2(value: float) -> str:
    return f"{round(value):,}".replace(",", " ")


@dataclass(frozen=True, slots=True)
class GridSummary:
    """What the estimate needs from the initial grid.

    ``cell_km_from`` is the requested or derived cell size and ``cell_km_to`` the size after
    fitting ``max_cells``; they differ only when the cap enlarged the cells.
    """

    cells: int
    cell_km_from: float
    cell_km_to: float


@dataclass(frozen=True, slots=True)
class _Figures:
    searches: int
    searches_hi: int
    high: int
    has_proxies: bool


def build_estimate(
    area: GeoArea,
    spec: JobSpec,
    settings: CoverageSettings,
    grid: GridSummary,
    *,
    has_proxies: bool,
) -> PlanEstimate:
    """Return the estimate for the initial ``grid`` laid out for ``spec`` over ``area``."""
    s = settings
    cells = grid.cells
    keywords = len(spec.keywords)
    searches = cells * keywords
    budget = max(cells, spec.grid.max_cells)
    searches_hi = min(math.ceil(cells * s.est_split_factor_high), budget) * keywords
    search_s = (
        s.est_search_s_browser if spec.collect_mode is CollectMode.DETAILED else s.est_search_s_fast
    )
    places = _Bounds(
        _cap(searches * s.est_places_per_search.min, spec.max_results),
        _cap(searches_hi * s.est_places_per_search.max, spec.max_results),
    )
    collect = _Bounds(searches * search_s.min, searches_hi * search_s.max)
    detail = _Bounds(0.0, 0.0)
    if spec.collect_mode is CollectMode.HYBRID:
        per_place = s.est_detail_s_per_place
        detail = _Bounds(
            places.low * s.est_detail_fraction.min * per_place,
            places.high * s.est_detail_fraction.max * per_place,
        )
    site_share = s.est_site_fraction * _site_seconds(s, spec.enrich_mode) / s.site_concurrency
    enrich = _Bounds(places.low * site_share, places.high * site_share)
    low = math.ceil(collect.low + detail.low + enrich.low)
    high = max(low, math.ceil(collect.high + detail.high + enrich.high))
    figures = _Figures(searches, searches_hi, high, has_proxies)
    return PlanEstimate(
        cells=cells,
        searches=searches,
        est_duration_s_low=low,
        est_duration_s_high=high,
        warnings=_warnings(area, spec, s, grid, figures),
    )


def _warnings(
    area: GeoArea, spec: JobSpec, s: CoverageSettings, grid: GridSummary, fig: _Figures
) -> tuple[str, ...]:
    out: list[str] = []
    size = area_km2(area.bbox)
    max_cells = spec.grid.max_cells
    if size > s.coverage_warn_area_km2:
        out.append(
            f"{WARN_VERY_LARGE_AREA}: Area is about {_km2(size)} km²; initial cells are "
            f"{grid.cell_km_to:.1f} km wide, so coverage of dense zones depends on splitting"
        )
    if grid.cell_km_to > grid.cell_km_from:
        out.append(
            f"{WARN_CELL_CAP_HIT}: Cells grew from {grid.cell_km_from:.2f} km to "
            f"{grid.cell_km_to:.2f} km to fit max_cells ({max_cells}); raise max_cells or "
            "shrink the area"
        )
    if grid.cells * SPLIT_HEADROOM_SHARE > max_cells:
        out.append(
            f"{WARN_NO_SPLIT_HEADROOM}: {grid.cells} initial cells leave little of the budget of "
            f"{max_cells} for adaptive splitting; saturated cells may be truncated"
        )
    if fig.searches_hi >= s.warn_searches_without_proxy and not fig.has_proxies:
        out.append(
            f"{WARN_LARGE_JOB_NO_PROXIES}: {fig.searches} to {fig.searches_hi} searches from one "
            "IP address; a block is likely, consider proxies or fewer keywords"
        )
    if fig.high > spec.max_duration_s:
        out.append(
            f"{WARN_MAY_EXCEED_MAX_DURATION}: The job may take up to {fig.high} s and stop as "
            f"partial (max_duration {spec.max_duration_s} s) before finishing"
        )
    return tuple(out)
