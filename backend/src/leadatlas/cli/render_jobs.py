"""Job tables and details for ``jobs list`` and ``jobs show`` (07 §13.1).

Only text the user typed (job name, keywords, city as typed), ids, enums, counts and
timestamps are shown; ``Job.error`` only on explicit request. The geocoded area name is a
remote value and is never shown.
"""

from datetime import datetime

from leadatlas.cli.render import short_id
from leadatlas.domain import BBoxLocation, CityLocation, Job, JsonValue, LocationSpec

_TIME = "%Y-%m-%d %H:%M"


def _ts(value: datetime | None) -> str:
    return "-" if value is None else value.strftime(_TIME)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def location_text(loc: LocationSpec) -> str:
    """The location as the user gave it."""
    if isinstance(loc, CityLocation):
        return loc.name + ("" if loc.country_code is None else f", {loc.country_code}")
    if isinstance(loc, BBoxLocation):
        b = loc.bbox
        return f"bbox {b.min_lat},{b.min_lng},{b.max_lat},{b.max_lng}"
    return f"{loc.center.lat},{loc.center.lng} r={loc.radius_m} m"


def jobs_table(jobs: tuple[Job, ...]) -> list[str]:
    """One line per job: short id, status, stage, places, created, name."""
    lines = [f"{'ID':<8}  {'STATUS':<9}  {'STAGE':<10}  {'PLACES':>7}  {'CREATED':<16}  NAME"]
    lines.extend(
        f"{short_id(j):<8}  {j.status.value:<9}  {j.progress.stage.value:<10}  "
        f"{j.progress.places_found:>7,}  {_ts(j.created_at):<16}  {j.spec.name}"
        for j in jobs
    )
    return lines


def job_json(job: Job, *, show_error: bool = False) -> dict[str, JsonValue]:
    """A job as JSON with the same hygiene as the text form."""
    spec, p = job.spec, job.progress
    data: dict[str, JsonValue] = {
        "job_id": str(job.id),
        "name": spec.name,
        "status": job.status.value,
        "stop_reason": None if job.stop_reason is None else job.stop_reason.value,
        "stage": p.stage.value,
        "keywords": list(spec.keywords),
        "location": location_text(spec.location),
        "collect_mode": spec.collect_mode.value,
        "enrich_mode": spec.enrich_mode.value,
        "max_results": spec.max_results,
        "max_duration_s": spec.max_duration_s,
        "progress": p.model_dump(mode="json", exclude={"updated_at"}),
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
    }
    if show_error:
        data["error"] = job.error
    return data


def job_lines(job: Job, *, show_error: bool = False) -> list[str]:
    """The ``jobs show`` block."""
    spec, p = job.spec, job.progress
    status = job.status.value + ("" if job.stop_reason is None else f" ({job.stop_reason.value})")
    lines = [
        f"Job        {job.id}",
        f"Name       {spec.name}",
        f"Status     {status}   stage {p.stage.value}",
        f"Keywords   {', '.join(spec.keywords)}",
        f"Location   {location_text(spec.location)}",
        f"Mode       {spec.collect_mode.value}   enrich {spec.enrich_mode.value}   "
        f"max results {spec.max_results or '-'}   max duration {spec.max_duration_s} s",
        f"Cells      {p.cells_done}/{p.cells_total} done, {p.cells_blocked} blocked, "
        f"{p.cells_truncated} truncated",
        f"Places     {p.places_found:,} found, {p.places_new:,} new",
        f"Details    {p.details_done}/{p.details_total}   "
        f"sites {p.websites_done}/{p.websites_total}",
        f"Created    {_ts(job.created_at)}   started {_ts(job.started_at)}   "
        f"finished {_ts(job.finished_at)}",
    ]
    if show_error:
        lines.append(f"Error      {job.error or '-'}")
    return lines
