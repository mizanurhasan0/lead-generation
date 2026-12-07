"""Golden snapshots: every field of every parsed record equals ``expected/<fixture>.json``.

The snapshots were generated from the parser output on 2026-11-27 and checked by hand
against the raw fixtures (see the inline assertions in ``test_parser_fixtures.py``).
Tests never rewrite them. After a deliberate parser change, regenerate and review the diff:

    cd backend && uv run python -m tests.unit.maps.test_parser_snapshots
"""

import json
from pathlib import Path

import pytest

from leadatlas.domain import ParseResult
from tests.unit.maps.test_parser_support import FIXTURES, parse_fixture

EXPECTED = Path(__file__).resolve().parent / "expected"
SNAPSHOT_FIXTURES = tuple(sorted(p.name for p in FIXTURES.glob("*.txt")))


def snapshot(result: ParseResult) -> dict[str, object]:
    """The JSON form of a parse result that the snapshot files hold."""
    return {
        "raw_count": result.raw_count,
        "warnings": list(result.warnings),
        "fallback_hits": dict(result.fallback_hits),
        "places": [place.model_dump(mode="json") for place in result.places],
    }


def flatten(value: object, prefix: str = "") -> dict[str, object]:
    """Dotted path -> leaf value, so a mismatch names the exact field."""
    if isinstance(value, dict):
        out: dict[str, object] = {}
        for key, item in value.items():
            out.update(flatten(item, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: value}


def expected_path(fixture: str) -> Path:
    return EXPECTED / fixture.replace(".txt", ".json")


def test_every_fixture_has_a_snapshot() -> None:
    assert len(SNAPSHOT_FIXTURES) == 9
    assert sorted(p.name for p in EXPECTED.glob("*.json")) == sorted(
        expected_path(name).name for name in SNAPSHOT_FIXTURES
    )


@pytest.mark.parametrize("fixture", SNAPSHOT_FIXTURES)
def test_parser_matches_snapshot_field_by_field(fixture: str) -> None:
    expected = json.loads(expected_path(fixture).read_text(encoding="utf-8"))
    actual = json.loads(json.dumps(snapshot(parse_fixture(fixture))))
    assert actual["raw_count"] == expected["raw_count"]
    assert actual["warnings"] == expected["warnings"]
    assert actual["fallback_hits"] == expected["fallback_hits"]
    assert len(actual["places"]) == len(expected["places"])
    for index, (got, want) in enumerate(zip(actual["places"], expected["places"], strict=True)):
        got_fields, want_fields = flatten(got), flatten(want)
        assert sorted(got_fields) == sorted(want_fields), f"record {index}: field set"
        for field, value in want_fields.items():
            assert got_fields[field] == value, f"record {index} ({want['name']}): {field}"


def regenerate() -> None:
    """Rewrite every snapshot from the current parser output (manual use only)."""
    EXPECTED.mkdir(exist_ok=True)
    for fixture in SNAPSHOT_FIXTURES:
        text = json.dumps(snapshot(parse_fixture(fixture)), ensure_ascii=False, indent=1)
        expected_path(fixture).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    regenerate()
