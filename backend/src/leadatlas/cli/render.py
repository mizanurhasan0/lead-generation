"""Human and JSON renderings of estimates, progress and run summaries (07 §14).

Output hygiene (07 §14.4): only counts, enum values, ids, timestamps, file paths and text the
user typed appear here. No scraped value (names, addresses, emails, phones, URLs, titles,
geocoder names, remote errors, ``Job.error``) is ever rendered by this module.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from leadatlas.cli.stats import LeadStats, percent
from leadatlas.domain import (
    ExportFormat,
    ExportProfile,
    Job,
    JobSpec,
    JobStatus,
    JsonValue,
    PlanEstimate,
)
from leadatlas.export import ExportResult

SHORT_ID_LEN: Final = 8
_KIB: Final = 1024
SECONDS_RANGE_MAX: Final = 120
"""Estimates under two minutes read better in seconds."""
DASH: Final = "–"  # noqa: RUF001 - the typographic range dash of 07 §14.1
TIMES: Final = "×"  # noqa: RUF001 - the multiplication sign of 07 §14.1
_RESUMABLE: Final = frozenset({JobStatus.PARTIAL, JobStatus.CANCELLED, JobStatus.FAILED})


def short_id(job: Job) -> str:
    """The first 8 hex characters of the job id."""
    return job.id.hex[:SHORT_ID_LEN]


def thousands(n: int) -> str:
    """``1204`` as ``1,204``."""
    return f"{n:,}"


def clock_text(seconds: float) -> str:
    """``HH:MM:SS`` (``MM:SS`` under an hour)."""
    total = max(round(seconds), 0)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def size_text(size: int) -> str:
    """Bytes as ``B``, ``KiB`` or ``MiB``."""
    if size < _KIB:
        return f"{size} B"
    if size < _KIB * _KIB:
        return f"{round(size / _KIB):,} KiB"
    return f"{size / (_KIB * _KIB):,.1f} MiB"


def duration_range(low: int, high: int) -> str:
    """An estimate range in seconds or minutes."""
    if high < SECONDS_RANGE_MAX:
        return f"{low}{DASH}{high} s"
    return f"{round(low / 60)}{DASH}{-(-high // 60)} min"


def estimate_lines(estimate: PlanEstimate, spec: JobSpec) -> list[str]:
    """The plan block shown before a job starts (07 §14.1); warnings are our planner's text."""
    keywords = len(spec.keywords)
    low, high = estimate.est_duration_s_low, estimate.est_duration_s_high
    lines = [
        f"Plan: {keywords} keyword{'s' if keywords != 1 else ''} {TIMES} {estimate.cells} cells = "
        f"{estimate.searches} searches (cells may split up to depth {spec.grid.max_depth})",
        f"Estimated time: {duration_range(low, high)}"
        f"   Mode: {spec.collect_mode.value}   Enrichment: {spec.enrich_mode.value}",
    ]
    lines.extend(f"Warning: {w}" for w in estimate.warnings)
    return lines


def estimate_json(estimate: PlanEstimate) -> JsonValue:
    """The estimate as JSON."""
    return {
        "cells": estimate.cells,
        "searches": estimate.searches,
        "est_duration_s_low": estimate.est_duration_s_low,
        "est_duration_s_high": estimate.est_duration_s_high,
        "warnings": list(estimate.warnings),
    }


def progress_fields(job: Job, now: datetime) -> dict[str, int | str]:
    """The live progress values of 07 §14.2."""
    p = job.progress
    started = job.started_at or job.created_at
    return {
        "stage": p.stage.value,
        "cells": f"{p.cells_done}/{p.cells_total}",
        "blocked": p.cells_blocked,
        "places": p.places_found,
        "new": p.places_new,
        "details": f"{p.details_done}/{p.details_total}",
        "sites": f"{p.websites_done}/{p.websites_total}",
        "elapsed_s": max(round((now - started).total_seconds()), 0),
    }


def progress_tty(job: Job, now: datetime) -> str:
    """The redrawn TTY progress line."""
    f = progress_fields(job, now)
    return (
        f"[{f['stage']}] cells {f['cells']} ({f['blocked']} blocked) · places {f['places']} "
        f"({f['new']} new) · details {f['details']} · sites {f['sites']} · "
        f"{clock_text(float(f['elapsed_s']))}"
    )


def progress_plain(job: Job, now: datetime) -> str:
    """The plain progress line for pipes and agents."""
    f = progress_fields(job, now)
    return "progress " + " ".join(f"{k}={v}" for k, v in f.items())


@dataclass(frozen=True, slots=True)
class OutputInfo:
    """A written file, for the summary."""

    path: Path
    fmt: ExportFormat
    profile: ExportProfile
    result: ExportResult


def export_failure(exc: BaseException, path: Path | None) -> str:
    """The one-line warning for an export that could not write its file.

    Only the exception class is named: messages of storage and disk errors may carry remote
    text. The output path is the user's own, so it may appear; without ``--overwrite`` a file
    that appeared there during the run is kept, and the user is told why nothing was written.
    """
    if isinstance(exc, FileExistsError) and path is not None:
        return f"Export failed: {path} appeared during the run; pass --overwrite to replace it"
    return f"Export failed: {type(exc).__name__}"


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Everything the final summary prints: counts and paths only."""

    job: Job
    duration_s: float
    stats: LeadStats
    output: OutputInfo | None


def _rate(n: int, whole: int) -> str:
    pct = percent(n, whole)
    return f"{thousands(n)} ({'n/a' if pct is None else f'{pct}%'})"


def summary_lines(s: RunSummary) -> list[str]:
    """The human summary of 07 §14.3."""
    job, st, p = s.job, s.stats, s.job.progress
    status = job.status.value.upper()
    if job.stop_reason is not None and job.status in {JobStatus.PARTIAL, JobStatus.CANCELLED}:
        status += f" ({job.stop_reason.value})"
    lines = [
        f"Job {short_id(job)}  {status}  {clock_text(s.duration_s)}",
        f"Cells      {thousands(p.cells_done)}/{thousands(p.cells_total)} done, "
        f"{thousands(p.cells_blocked)} blocked",
        f"Places     {thousands(p.places_found)} found, {thousands(p.places_new)} new, "
        f"{thousands(st.in_area)} in area",
        f"Phones     {_rate(st.phones, st.leads):<16} Emails    {_rate(st.emails, st.leads):<16} "
        f"Verified emails {_rate(st.verified_emails, st.leads)}",
        f"Socials    {_rate(st.socials, st.leads):<16} Websites  {thousands(st.websites)} crawled",
    ]
    if s.output is not None:
        o = s.output
        lines.append(
            f"Output     {o.path}  ({o.fmt.value}, {o.profile.value}, "
            f"{thousands(o.result.rows)} rows, {size_text(o.result.size_bytes)})"
        )
    if job.status is JobStatus.FAILED:
        lines.append(f"Job failed; see `leadatlas jobs show {short_id(job)} --show-error`")
    if job.status in _RESUMABLE:
        lines.append(f"Resume with: leadatlas jobs resume {short_id(job)}")
    return lines


def summary_json(s: RunSummary) -> JsonValue:
    """The ``--json`` summary object of 07 §14.3."""
    job, st, p = s.job, s.stats, s.job.progress
    output: JsonValue = None
    if s.output is not None:
        o = s.output
        output = {
            "path": str(o.path),
            "format": o.fmt.value,
            "profile": o.profile.value,
            "rows": o.result.rows,
            "size_bytes": o.result.size_bytes,
            "sha256": o.result.sha256,
        }
    return {
        "job_id": str(job.id),
        "status": job.status.value,
        "stop_reason": None if job.stop_reason is None else job.stop_reason.value,
        "duration_s": round(s.duration_s, 3),
        "cells": {"total": p.cells_total, "done": p.cells_done, "blocked": p.cells_blocked},
        "places": {"found": p.places_found, "new": p.places_new, "in_area": st.in_area},
        "rates": stats_json(st),
        "output": output,
    }


def stats_json(st: LeadStats) -> JsonValue:
    """The counters as JSON (absolute counts; ``leads`` is the denominator)."""
    return {
        "leads": st.leads,
        "phones": st.phones,
        "emails": st.emails,
        "verified_emails": st.verified_emails,
        "socials": st.socials,
        "websites": st.websites,
    }
