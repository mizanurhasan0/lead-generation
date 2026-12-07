"""``jobs`` never reads real time or randomness itself (06 C3 acceptance, lint test)."""

import re
from pathlib import Path

import leadatlas.jobs

FORBIDDEN = re.compile(
    r"datetime\.now\(|asyncio\.sleep\(|asyncio\.timeout\(|\btime\.\w+\(|\brandom\.\w+\(|"
    r"^import (time|random)\b|^from (time|random) import",
    re.MULTILINE,
)
MAX_LINES = 300


def sources() -> list[Path]:
    return sorted(Path(leadatlas.jobs.__file__).parent.glob("*.py"))


def test_no_wall_clock_or_randomness_in_jobs() -> None:
    offenders = {p.name: FORBIDDEN.findall(p.read_text()) for p in sources()}
    assert {name: hits for name, hits in offenders.items() if hits} == {}


def test_every_jobs_file_is_short() -> None:
    long = {p.name: n for p in sources() if (n := len(p.read_text().splitlines())) > MAX_LINES}
    assert long == {}
