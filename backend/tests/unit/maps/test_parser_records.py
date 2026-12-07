"""Record location and record-level failures (02 §2.3 to §2.5, §2.8).

Drift payloads are built in memory from the captured fixtures (02 §11).
"""

import json
from typing import Any

import pytest

from leadatlas.domain import FormatChanged, Place
from leadatlas.maps import parser_build
from leadatlas.maps.parser import GooglePlaceParser
from leadatlas.maps.parser_normalize import text
from leadatlas.maps.parser_types import Candidate, FieldRule, ParserLimits
from leadatlas.maps.parser_validators import data_id_ok
from tests.fakes import FakeClock
from tests.unit.maps.test_parser_support import (
    encode,
    first_business,
    make_parser,
    parse_fixture,
    records_of,
    root_of,
    set_path,
    single_record_payload,
)

AUSTIN = "search_state_austin.txt"


def parse_one(business: list[object]) -> tuple[Place, dict[str, int], tuple[str, ...]]:
    result = make_parser().parse_search(single_record_payload(business))
    assert len(result.places) == 1
    return result.places[0], dict(result.fallback_hits), result.warnings


def field_value(place: object, field: str) -> object:
    value = place
    for part in field.split("."):
        value = getattr(value, part)
    return value


def test_fast_locator_drift_uses_walk() -> None:
    root = root_of(AUSTIN)
    records = records_of(root)
    root[64] = None
    root[70] = [{"moved": [[None, r] for r in records]}]
    result = make_parser().parse_search(encode(root))
    assert [p.name for p in result.places] == [p.name for p in parse_fixture(AUSTIN).places]
    assert dict(result.fallback_hits) == {"_locator": 1}
    assert result.raw_count == 5


def test_root64_without_records_falls_back() -> None:
    root = root_of(AUSTIN)
    records = records_of(root)
    root[64] = [[None, {"x": 1}]]
    root[71] = records
    result = make_parser().parse_search(encode(root))
    assert len(result.places) == 5
    assert result.fallback_hits["_locator"] == 1


def test_sponsored_entries_skipped_and_not_counted() -> None:
    root = root_of(AUSTIN)
    entries = root[64]
    assert isinstance(entries, list)
    ad: list[object] = [None] * 20
    ad[11] = "Sponsored Coffee"
    entries.insert(0, [None, ad])
    result = make_parser().parse_search(encode(root))
    assert result.raw_count == 5
    assert "Sponsored Coffee" not in [p.name for p in result.places]


def test_nested_related_places_not_emitted() -> None:
    root = root_of(AUSTIN)
    outer, inner = records_of(root)[:2]
    outer[250] = [inner]
    root[64] = None
    root[70] = [outer]
    result = make_parser().parse_search(encode(root))
    assert [p.name for p in result.places] == ["Dear Diary Coffee"]


def test_record_without_name_dropped() -> None:
    root = root_of(AUSTIN)
    set_path(records_of(root)[1], (11,), None)
    result = make_parser().parse_search(encode(root))
    assert len(result.places) == 4
    assert "record_dropped:no_name:1" in result.warnings


def test_record_without_id_dropped() -> None:
    names_only = (FieldRule("name", (Candidate((11,)),), text(300)),)
    parser = GooglePlaceParser(FakeClock(), table=names_only)
    result = parser.parse_search(single_record_payload(first_business()))
    assert result.places == ()
    assert result.warnings == ("raw_count:1", "record_dropped:no_id:1")


def test_all_records_unusable_raises() -> None:
    root = root_of(AUSTIN)
    for business in records_of(root)[:3]:
        set_path(business, (11,), "")
    entries = root[64]
    assert isinstance(entries, list)
    root[64] = entries[:3]
    with pytest.raises(FormatChanged, match="all_records_unusable"):
        make_parser().parse_search(encode(root))
    root[64] = entries[:2]
    result = make_parser().parse_search(encode(root))
    assert result.places == ()
    assert "record_dropped:no_name:2" in result.warnings


def test_one_bad_record_does_not_abort() -> None:
    def explode(raw: object, _ctx: object) -> str | None:
        if raw == "Bennu Coffee":
            raise RuntimeError("boom")
        return raw if isinstance(raw, str) else None

    table = (
        FieldRule("ids.data_id", (Candidate((10,)),), text(40), data_id_ok),
        FieldRule("name", (Candidate((11,)),), explode),
    )
    result = GooglePlaceParser(FakeClock(), table=table).parse_search(encode(root_of(AUSTIN)))
    assert len(result.places) == 4
    assert "rule_error:name:1" in result.warnings
    assert "record_dropped:no_name:1" in result.warnings


def test_invalid_model_value_is_a_record_error() -> None:
    def rating(raw: object, _ctx: object) -> float | None:
        return 9.0 if raw == 4.5 else None

    table = (
        FieldRule("name", (Candidate((11,)),), text(300)),
        FieldRule("ids.data_id", (Candidate((10,)),), text(40)),
        FieldRule("rating", (Candidate((4, 7)),), rating),
    )
    result = GooglePlaceParser(FakeClock(), table=table).parse_search(encode(root_of(AUSTIN)))
    assert len(result.places) == 3
    assert "record_error:2" in result.warnings


def test_duplicate_records_first_wins() -> None:
    root = root_of(AUSTIN)
    entries = root[64]
    assert isinstance(entries, list)
    twin = json.loads(json.dumps(entries[0]))
    set_path(twin, (1, 11), "Other name")
    entries.append(twin)
    result = make_parser().parse_search(encode(root))
    assert len(result.places) == 5
    assert "duplicate:1" in result.warnings
    assert "Other name" not in [p.name for p in result.places]


def test_field_dead_warning() -> None:
    root = root_of(AUSTIN)
    for business in records_of(root):
        set_path(business, (9,), None)
    result = make_parser().parse_search(encode(root))
    assert len(result.places) == 5
    assert "field_dead:location" in result.warnings
    four = root_of(AUSTIN)
    for business in records_of(four)[:4]:
        set_path(business, (9,), None)
    assert "field_dead:location" not in make_parser().parse_search(encode(four)).warnings


def test_record_cap_truncates() -> None:
    parser = GooglePlaceParser(FakeClock(), limits=ParserLimits(max_records=3))
    result = parser.parse_search(encode(root_of(AUSTIN)))
    assert len(result.places) == 3
    assert "truncated:records" in result.warnings
    legacy = parser.parse_search(encode(root_of("search_page_austin_legacy_layout.txt")))
    assert "truncated:records" in legacy.warnings
    root = root_of(AUSTIN)
    records = records_of(root)
    root[64] = None
    root[70] = records
    walked = parser.parse_search(encode(root))
    assert len(walked.places) == 3
    assert "truncated:records" in walked.warnings


def test_walk_budget_exhausted() -> None:
    root = root_of(AUSTIN)
    records = records_of(root)
    root[64] = None
    root[70] = [[[0] * 100], records]
    parser = GooglePlaceParser(FakeClock(), limits=ParserLimits(walk_max_nodes=50))
    result = parser.parse_search(encode(root))
    assert "walk_budget_exhausted" in result.warnings


def test_error_outside_a_rule_drops_only_that_record(monkeypatch: pytest.MonkeyPatch) -> None:
    real = parser_build._to_place
    calls = {"n": 0}

    def flaky(*args: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("unexpected")
        return real(*args)

    monkeypatch.setattr(parser_build, "_to_place", flaky)
    result = make_parser().parse_search(encode(root_of(AUSTIN)))
    assert len(result.places) == 4
    assert "record_error:1" in result.warnings


def test_duplicates_do_not_count_toward_field_dead() -> None:
    root = root_of(AUSTIN)
    entries = root[64]
    assert isinstance(entries, list)
    twin = json.loads(json.dumps(entries[0]))
    set_path(twin, (1, 9), None)
    entries.extend([twin] * 5)
    result = make_parser().parse_search(encode(root))
    assert "duplicate:5" in result.warnings
    assert not any(w.startswith("field_dead") for w in result.warnings)
