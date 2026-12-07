"""Source scans for the hard rules of 02-maps.md section 0 and the acceptance list of section 13.

The ruff banned-API rule named in 02 §13 lives in ``pyproject.toml`` (not owned by this task), so
the same guarantee is checked here by scanning the collector sources.
"""

import re
from pathlib import Path

import pytest

import leadatlas.maps
from leadatlas.maps import (
    PATH_TABLE,
    BrowserCollector,
    BrowserManager,
    FastCollector,
    GoogleDetailEnricher,
    GooglePlaceParser,
    HybridCollector,
    MapsTuning,
)

MAPS_SRC = Path(leadatlas.maps.__file__).resolve().parent
SOURCES = sorted(MAPS_SRC.glob("*.py"))
MAX_LINES = 310


def _code(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "pattern",
    [
        r"\buser_agent\s*=",  # no UA override anywhere (``self._user_agent`` is a cache)
        r"headless\s*=\s*True",
        r"stealth",
        r"add_init_script",
        r"defineProperty\(\s*navigator",
        r"--headless",
        r"x-maps-bgkey",
    ],
)
def test_no_user_agent_override_or_stealth(pattern: str) -> None:
    offenders = [p.name for p in SOURCES if re.search(pattern, _code(p), re.IGNORECASE)]
    assert offenders == []


@pytest.mark.parametrize(
    "pattern",
    [
        r"^\s*import time\b",
        r"^\s*from time import",
        r"^\s*import random\b",
        r"\basyncio\.sleep\(",
        r"\btime\.sleep\(",
        r"datetime\.now\(",
        r"datetime\.utcnow\(",
        r"\bprint\(",
    ],
)
def test_no_direct_sleep_clock_or_randomness(pattern: str) -> None:
    offenders = [p.name for p in SOURCES if re.search(pattern, _code(p), re.MULTILINE)]
    assert offenders == []


def test_files_stay_small() -> None:
    sizes = {p.name: len(p.read_text(encoding="utf-8").splitlines()) for p in SOURCES}
    assert {name: n for name, n in sizes.items() if n > MAX_LINES} == {}


def test_public_exports() -> None:
    required = {
        "GooglePlaceParser",
        "FastCollector",
        "BrowserCollector",
        "HybridCollector",
        "GoogleDetailEnricher",
        "BrowserManager",
        "MapsTuning",
        "PATH_TABLE",
    }
    assert required <= set(leadatlas.maps.__all__)
    assert PATH_TABLE
    assert BrowserCollector.mode.value == "detailed"
    assert FastCollector.mode.value == "fast"
    assert HybridCollector.mode.value == "hybrid"
    assert all(cls.__doc__ for cls in (BrowserManager, GoogleDetailEnricher, GooglePlaceParser))
    assert MapsTuning().fast_page_size == 20


def test_public_classes_have_docstrings() -> None:
    for name in leadatlas.maps.__all__:
        obj = getattr(leadatlas.maps, name)
        if isinstance(obj, type):
            assert obj.__doc__, name
