"""Search options to ``JobSpec`` and output options to an ``OutputPlan`` (07 §13, §15 step 1)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from leadatlas.cli.exits import UsageProblem
from leadatlas.cli.options import (
    OutputPlan,
    check_directory,
    check_target,
    infer_format,
    merge_keywords,
    parse_bbox,
    parse_center,
    parse_duration,
    parse_radius,
    read_keywords_file,
    validation_problem,
)
from leadatlas.domain import CollectMode, EnrichMode, ExportFormat, ExportProfile, JobSpec

NAME_MAX: Final = 120


@dataclass(frozen=True, slots=True)
class SearchArgs:  # one field per search option of 07 §13
    """The raw search options as typed."""

    keywords: list[str]
    keywords_file: Path | None
    city: str | None
    country: str | None
    center: str | None
    radius: str | None
    bbox: str | None
    language: str
    mode: CollectMode
    enrich: EnrichMode
    verify_emails: bool
    tech: bool
    max_results: int | None
    max_duration: str
    grid_cell_km: float | None
    grid_max_depth: int
    grid_saturation: int
    grid_max_cells: int
    strict_clip: bool
    score_profile: str
    name: str | None


@dataclass(frozen=True, slots=True)
class OutputArgs:
    """The raw output options as typed."""

    out: Path | None
    fmt: ExportFormat | None
    profile: ExportProfile
    include_out_of_area: bool
    overwrite: bool
    no_export: bool = False


def _location(a: SearchArgs) -> tuple[dict[str, object], str]:
    given = [
        opt for opt, v in (("--city", a.city), ("--center", a.center), ("--bbox", a.bbox)) if v
    ]
    if len(given) != 1:
        msg = "exactly one of --city, --center, --bbox is required"
        raise UsageProblem(msg + (f" (got {', '.join(given)})" if given else ""))
    if a.radius is not None and a.center is None:
        raise UsageProblem("--radius needs --center")
    if a.city is not None:
        return {"kind": "city", "name": a.city.strip(), "country_code": a.country}, a.city
    if a.center is not None:
        if a.radius is None:
            raise UsageProblem("--center needs --radius")
        loc = {
            "kind": "radius",
            "center": parse_center(a.center),
            "radius_m": parse_radius(a.radius),
        }
        return loc, f"{a.center} r={a.radius}"
    bbox = a.bbox or ""  # the only option left (exactly one is set, checked above)
    return {"kind": "bbox", "bbox": parse_bbox(bbox)}, bbox


def build_spec(a: SearchArgs) -> JobSpec:
    """Validate the options into a ``JobSpec``; any problem is a usage error naming the field."""
    from_file = [] if a.keywords_file is None else read_keywords_file(a.keywords_file)
    keywords = merge_keywords(a.keywords, from_file)
    if not keywords:
        raise UsageProblem("give at least one keyword (argument or --keywords-file)")
    location, location_text = _location(a)
    name = a.name if a.name is not None else f"{keywords[0]} — {location_text}"[:NAME_MAX]
    grid: dict[str, object] = {
        "initial_cell_km": a.grid_cell_km,
        "max_depth": a.grid_max_depth,
        "saturation_threshold": a.grid_saturation,
        "max_cells": a.grid_max_cells,
        "strict_clip": a.strict_clip,
    }
    fields: dict[str, object] = {
        "name": name,
        "keywords": tuple(keywords),
        "location": location,
        "country_code": a.country,
        "language": a.language,
        "collect_mode": a.mode,
        "enrich_mode": a.enrich,
        "verify_emails": a.verify_emails,
        "detect_tech": a.tech,
        "max_results": a.max_results,
        "max_duration_s": parse_duration(a.max_duration),
        "grid": grid,
        "score_profile": a.score_profile,
    }
    try:
        return JobSpec.model_validate(fields)
    except ValidationError as exc:
        raise validation_problem(exc) from exc


def output_plan(o: OutputArgs) -> OutputPlan:
    """Pre-flight the output options before anything starts (format, directory, overwrite)."""
    fmt = infer_format(o.out, o.fmt)
    path = None
    if o.out is not None and not o.no_export:
        path = check_target(o.out, overwrite=o.overwrite)
    elif not o.no_export:
        check_directory(Path.cwd())  # the default file goes there; fail before any job starts
    return OutputPlan(path, fmt, o.profile, o.include_out_of_area, o.overwrite, not o.no_export)


def with_path(plan: OutputPlan, path: Path) -> OutputPlan:
    """The plan with a default path filled in, checked like an explicit ``--out``."""
    target = check_target(path, overwrite=plan.overwrite)
    return OutputPlan(
        target, plan.fmt, plan.profile, plan.include_out_of_area, plan.overwrite, plan.enabled
    )


def with_own_default(plan: OutputPlan, path: Path) -> OutputPlan:
    """The plan with the default file of a job that is about to run (``default_out``).

    The name holds the job's id, so a file there is that job's own earlier export, for example
    the one of the run that printed "Resume with: …": running the job again replaces it without
    ``--overwrite``. Only for a job that runs now (``search`` creates it, ``jobs resume``
    continues it); ``export --job`` writes no job and goes through ``with_path`` like ``--out``.
    """
    target = check_target(path, overwrite=True)
    return OutputPlan(target, plan.fmt, plan.profile, plan.include_out_of_area, True, plan.enabled)
