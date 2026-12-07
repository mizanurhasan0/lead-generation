"""Lint test: only ``reliability/clock.py`` may use real time, randomness or uuid4 (06 C3)."""

import ast
from pathlib import Path

import pytest

import leadatlas

PACKAGE_ROOT = Path(leadatlas.__file__).parent
CHECKED = ("reliability", "jobs")
ALLOWED = PACKAGE_ROOT / "reliability" / "clock.py"
FORBIDDEN_MODULES = frozenset({"time", "random"})
FORBIDDEN_ATTRS = {
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("date", "today"),
    ("asyncio", "sleep"),
    ("asyncio", "timeout"),
    ("asyncio", "timeout_at"),
    ("asyncio", "wait_for"),
    ("uuid", "uuid1"),
    ("uuid", "uuid4"),
}


def _owner(node: ast.expr) -> str | None:
    """Last name of the expression an attribute hangs off (``datetime`` in
    ``datetime.datetime.now``)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def violations_in(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split(".")[0] in FORBIDDEN_MODULES]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in FORBIDDEN_MODULES:
                found.append(node.module)
            found += [
                f"{node.module}.{a.name}"
                for a in node.names
                if (node.module.rsplit(".", 1)[-1], a.name) in FORBIDDEN_ATTRS
            ]
        elif isinstance(node, ast.Attribute) and (_owner(node.value), node.attr) in FORBIDDEN_ATTRS:
            found.append(f"{_owner(node.value)}.{node.attr}")
    return found


def violations(path: Path) -> list[str]:
    names = violations_in(path.read_text(encoding="utf-8"))
    return [f"{path.relative_to(PACKAGE_ROOT)}: {name}" for name in names]


def test_no_wall_clock_or_randomness_outside_clock_module() -> None:
    files = [p for module in CHECKED for p in (PACKAGE_ROOT / module).rglob("*.py") if p != ALLOWED]
    assert files
    problems = [v for path in files for v in violations(path)]
    assert problems == []


def test_checker_detects_forbidden_calls() -> None:
    assert violations(ALLOWED)  # clock.py itself uses them, proving the checker sees them


@pytest.mark.parametrize(
    "source",
    [
        "import datetime\nx = datetime.datetime.now()",
        "import datetime\nx = datetime.datetime.utcnow()",
        "from datetime import datetime\nx = datetime.now()",
        "import uuid\nx = uuid.uuid4()",
        "import uuid\nx = uuid.uuid1()",
        "from uuid import uuid4",
        "import time",
        "from random import random",
        "import asyncio\nasyncio.sleep(1)",
    ],
)
def test_checker_catches(source: str) -> None:
    assert violations_in(source)


def test_checker_allows_injected_use() -> None:
    assert violations_in("import uuid\nx = uuid.UUID(int=1)\ny = clock.now()") == []
