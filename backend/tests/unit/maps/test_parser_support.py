"""Shared helpers for the parser tests: fixture loading and in-memory payload surgery.

Drift fixtures are never stored (02 §11); tests build them here by moving slots in a
loaded fixture.
"""

import copy
import json
from pathlib import Path

from leadatlas.domain import ParseResult, Place
from leadatlas.maps.parser import GooglePlaceParser
from tests.fakes import FakeClock

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "google"
PREFIX = ")]}'\n"

SEARCH_FIXTURES = (
    "search_state_austin.txt",
    "search_state_dhaka.txt",
    "search_page_austin_offset20.txt",
    "search_page_dhaka_offset20.txt",
    "search_last_page_austin_offset140.txt",
    "search_state_austin_headless_limited.txt",
    "search_page_austin_python_ua_limited.txt",
    "search_page_austin_legacy_layout.txt",
)


def raw_fixture(name: str) -> str:
    """The fixture body exactly as captured."""
    return (FIXTURES / name).read_text(encoding="utf-8")


def root_of(name: str) -> list[object]:
    """The decoded JSON root of a fixture (a fresh copy every call)."""
    body = raw_fixture(name)
    root = json.loads(body[body.index("\n") + 1 :])
    assert isinstance(root, list)
    return root


def records_of(root: list[object]) -> list[list[object]]:
    """The business arrays of a ``root[64]`` layout payload."""
    entries = root[64]
    assert isinstance(entries, list)
    result = []
    for entry in entries:
        assert isinstance(entry, list)
        business = entry[1]
        assert isinstance(business, list)
        result.append(business)
    return result


def encode(root: object, prefix: str = PREFIX) -> str:
    """Serialize a root back into a prefixed payload."""
    return prefix + json.dumps(root, ensure_ascii=False)


def set_path(node: object, path: tuple[int, ...], value: object) -> None:
    """Assign ``value`` at ``path`` inside nested lists."""
    current = node
    for index in path[:-1]:
        assert isinstance(current, list)
        current = current[index]
    assert isinstance(current, list)
    current[path[-1]] = value


def get_path(node: object, path: tuple[int, ...]) -> object:
    """Read the value at ``path`` inside nested lists."""
    current = node
    for index in path:
        assert isinstance(current, list)
        current = current[index]
    return current


def make_parser() -> GooglePlaceParser:
    """A parser with a fixed clock."""
    return GooglePlaceParser(FakeClock())


def parse_fixture(name: str) -> ParseResult:
    """Parse a search fixture with the default parser."""
    return make_parser().parse_search(raw_fixture(name))


def by_name(result: ParseResult, name: str) -> Place:
    """The parsed place with this name."""
    matches = [place for place in result.places if place.name == name]
    assert len(matches) == 1, name
    return matches[0]


def single_record_payload(business: list[object]) -> str:
    """A minimal ``root[64]`` payload holding one business array."""
    root: list[object] = [None] * 72
    root[64] = [[None, copy.deepcopy(business)]]
    return encode(root)


def first_business(name: str = "search_state_austin.txt") -> list[object]:
    """A fresh copy of the first business array of a fixture."""
    return records_of(root_of(name))[0]
