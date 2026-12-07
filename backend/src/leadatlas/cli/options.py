"""Option parsers and the output pre-flight (07 §13). Every failure is a usage error (exit 64)."""

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from leadatlas.cli.exits import UsageProblem
from leadatlas.domain import ExportFormat, ExportProfile
from leadatlas.export import EXTENSIONS, slugify

MIN_RADIUS_M: Final = 100
MAX_RADIUS_M: Final = 200_000
_NUMBER = r"([0-9]+(?:\.[0-9]+)?)"
_RADIUS = re.compile(_NUMBER + r"\s*(km|m)?", re.IGNORECASE)
_DURATION = re.compile(_NUMBER + r"\s*(s|m|h)?", re.IGNORECASE)
_DURATION_UNITS: Final = {"s": 1, "m": 60, "h": 3600}
_OUT_FORMATS: Final = {
    ".csv": ExportFormat.CSV,
    ".xlsx": ExportFormat.XLSX,
    ".ndjson": ExportFormat.JSON,
    ".json": ExportFormat.JSON,
    ".jsonl": ExportFormat.JSON,
}
OUT_NAME_MAX_BYTES: Final = 200
"""Longest ``--out`` file name accepted. The export writes ``.<name>.<token>.part`` (and, for a
moment, one more such file) next to it, and common filesystems allow 255 bytes per name."""


def _fail(option: str, message: str) -> UsageProblem:
    return UsageProblem(f"{option}: {message}")


def parse_radius(text: str) -> int:
    """``5``, ``5km`` or ``800m`` (no unit means km) to metres in 100..200,000."""
    match = _RADIUS.fullmatch(text.strip())
    if match is None:
        raise _fail("--radius", f"expected a number with optional km or m, got {text!r}")
    value = float(match[1]) * (1 if (match[2] or "km").lower() == "m" else 1000)
    metres = round(value)
    if not MIN_RADIUS_M <= metres <= MAX_RADIUS_M:
        raise _fail("--radius", f"must be between {MIN_RADIUS_M} m and {MAX_RADIUS_M // 1000} km")
    return metres


def parse_duration(text: str) -> int:
    """``90s``, ``45m``, ``2h`` or plain seconds to whole seconds (at least 1)."""
    match = _DURATION.fullmatch(text.strip())
    if match is None:
        raise _fail("--max-duration", f"expected e.g. 90s, 45m, 2h or seconds, got {text!r}")
    seconds = math.ceil(float(match[1]) * _DURATION_UNITS[(match[2] or "s").lower()])
    if seconds < 1:
        raise _fail("--max-duration", "must be at least 1 second")
    return seconds


def _floats(option: str, text: str, count: int) -> tuple[float, ...]:
    parts = [p.strip() for p in text.split(",")]
    try:
        values = tuple(float(p) for p in parts)
    except ValueError:
        values = ()
    if len(values) != count or not all(math.isfinite(v) for v in values):
        raise _fail(option, f"expected {count} comma-separated numbers, got {text!r}")
    return values


def parse_center(text: str) -> dict[str, float]:
    """``LAT,LNG`` as a ``GeoPoint`` mapping (range checks happen in the model)."""
    lat, lng = _floats("--center", text, 2)
    return {"lat": lat, "lng": lng}


def parse_bbox(text: str) -> dict[str, float]:
    """``MIN_LAT,MIN_LNG,MAX_LAT,MAX_LNG`` as a ``BBox`` mapping."""
    min_lat, min_lng, max_lat, max_lng = _floats("--bbox", text, 4)
    return {"min_lat": min_lat, "min_lng": min_lng, "max_lat": max_lat, "max_lng": max_lng}


def read_keywords_file(path: Path) -> list[str]:
    """One keyword per line; blank lines and ``#`` comments are ignored."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise _fail("--keywords-file", f"cannot read {path}: {type(exc).__name__}") from exc
    return [s for s in (line.strip() for line in lines) if s and not s.startswith("#")]


def merge_keywords(arguments: list[str], from_file: list[str]) -> list[str]:
    """Arguments then file lines, duplicates removed, order kept."""
    return list(dict.fromkeys([*arguments, *from_file]))


def validation_problem(exc: ValidationError) -> UsageProblem:
    """A Pydantic error as a usage error naming each field (input values are not echoed)."""
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"] if not isinstance(p, int)) or "input"
        parts.append(f"{loc}: {err['msg']}")
    return UsageProblem("invalid options: " + "; ".join(parts))


@dataclass(frozen=True, slots=True)
class OutputPlan:
    """Where and how a command writes its file; ``path`` is ``None`` until it is known."""

    path: Path | None
    fmt: ExportFormat
    profile: ExportProfile
    include_out_of_area: bool
    overwrite: bool
    enabled: bool


def infer_format(out: Path | None, fmt: ExportFormat | None) -> ExportFormat:
    """``--format``, else from the ``--out`` extension, else CSV; a conflict is a usage error."""
    from_ext = None if out is None else _OUT_FORMATS.get(out.suffix.lower())
    if fmt is not None and from_ext is not None and fmt is not from_ext:
        raise _fail("--format", f"{fmt.value} conflicts with the extension of {out}")
    return fmt or from_ext or ExportFormat.CSV


def check_directory(directory: Path) -> Path:
    """``directory`` as an absolute path; it must exist and be writable."""
    parent = directory.expanduser().absolute()
    if not parent.is_dir() or not os.access(parent, os.W_OK):
        raise _fail("--out", f"directory {parent} does not exist or is not writable")
    return parent


def check_target(path: Path, *, overwrite: bool) -> Path:
    """The absolute output path; its directory must be writable and the file new or replaceable.

    Anything at ``path`` counts, a symbolic link included: publishing never replaces a file
    without ``overwrite``, and for a dangling link that refusal would come only after the job.
    """
    target = path.expanduser().absolute()
    check_directory(target.parent)
    # The name is typed by the user (or comes from argv bytes); count its bytes as the filesystem
    # does, without failing on undecodable ones.
    if len(target.name.encode("utf-8", "surrogateescape")) > OUT_NAME_MAX_BYTES:
        raise _fail("--out", f"file name is too long (more than {OUT_NAME_MAX_BYTES} bytes)")
    if target.is_dir():
        raise _fail("--out", f"{target} is a directory")
    # ``os.path.lexists``: a link is looked at, not followed, so a dangling one is still taken.
    if not overwrite and target.exists(follow_symlinks=False):
        raise _fail("--out", f"{target} exists; pass --overwrite to replace it")
    return target


def default_out(name: str | None, suffix: str, fmt: ExportFormat) -> Path:
    """``./leadatlas-<slug>-<suffix>.<ext>`` in the working directory."""
    return Path.cwd() / f"leadatlas-{slugify(name)}-{suffix}.{EXTENSIONS[fmt]}"
