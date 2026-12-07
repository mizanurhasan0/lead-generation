"""Envelope handling, size guards and ``FormatChanged`` decisions (02 §2.2, §2.8, §2.9)."""

import json

import pytest

from leadatlas.domain import FormatChanged, PlaceSource
from leadatlas.maps.parser import GooglePlaceParser
from leadatlas.maps.parser_types import ParserLimits
from tests.fakes import FakeClock
from tests.unit.maps.test_parser_support import (
    encode,
    first_business,
    make_parser,
    parse_fixture,
    raw_fixture,
    root_of,
)

AUSTIN = "search_state_austin.txt"


def names(raw: str) -> list[str]:
    return [p.name for p in make_parser().parse_search(raw).places]


def body_without_prefix() -> str:
    raw = raw_fixture(AUSTIN)
    return raw[raw.index("\n") + 1 :]


def test_prefix_with_newline_stripped() -> None:
    assert len(names(raw_fixture(AUSTIN))) == 5


def test_prefix_without_newline_stripped() -> None:
    assert len(names(")]}'" + body_without_prefix())) == 5


def test_prefix_followed_by_junk_line_stripped() -> None:
    assert len(names(")]}'junk\n" + body_without_prefix())) == 5


def test_no_prefix_accepted() -> None:
    assert len(names(body_without_prefix())) == 5


def test_bom_and_whitespace_before_prefix() -> None:
    assert len(names("  \ufeff \n" + raw_fixture(AUSTIN))) == 5


def test_trailing_data_tolerated() -> None:
    result = make_parser().parse_search(raw_fixture(AUSTIN) + "\n" + "x" * 17)
    assert len(result.places) == 5
    assert "trailing_data" in result.warnings
    short = make_parser().parse_search(raw_fixture(AUSTIN) + " ]] ")
    assert "trailing_data" not in short.warnings


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("<html><body>sorry</body></html>", "not_json"),
        (")]}'\n<html>", "not_json"),
        ("", "empty_payload"),
        (" \ufeff\n\t", "empty_payload"),
        ("[1, 2", "bad_json"),
        ('{"a": }', "bad_json"),
        ("[" + "1" * 5000 + "]", "bad_json"),
    ],
)
def test_unusable_input_raises_format_changed(raw: str, reason: str) -> None:
    with pytest.raises(FormatChanged) as info:
        make_parser().parse_search(raw)
    assert str(info.value) == reason


def test_html_raises_format_changed_for_place_too() -> None:
    with pytest.raises(FormatChanged, match="not_json"):
        make_parser().parse_place("<!doctype html><html></html>")


def test_oversize_raises_format_changed() -> None:
    parser = GooglePlaceParser(FakeClock(), limits=ParserLimits(max_payload_chars=1_000))
    with pytest.raises(FormatChanged, match="payload_too_large"):
        parser.parse_search("[" + " " * 1_000 + "]")
    with pytest.raises(FormatChanged, match="payload_too_large"):
        make_parser().parse_search("x" * 8_000_001)


@pytest.mark.parametrize("depth", [100_000, 1_000_000])
def test_deep_nesting_raises_format_changed(depth: int) -> None:
    """Deep nesting never crashes. Whether the JSON decoder itself refuses 100,000 levels
    depends on the Python version (3.14 accepts them); then our bounded walks find no
    record and the large-payload rule fires instead."""
    with pytest.raises(FormatChanged, match=r"^(bad_json|no_records_in_large_payload)$"):
        make_parser().parse_search("[" * depth + "]" * depth)
    with pytest.raises(FormatChanged, match=r"^(bad_json|no_records_in_large_payload)$"):
        make_parser().parse_place("[" * depth + "]" * depth)


def test_whole_state_envelope_unwrapped() -> None:
    """The ``APP_INITIALIZATION_STATE`` form: the payload sits as a string in ``[3]["tg"][2]``."""
    payload = raw_fixture(AUSTIN)
    state = [
        [[29208.5, -97.7, 30.2], None, [1024, 768], 13.1],
        None,
        None,
        [None, {"tg": [None, None, payload]}],
    ]
    whole = make_parser().parse_search(json.dumps(state), source=PlaceSource.SEARCH_STATE)
    direct = make_parser().parse_search(payload, source=PlaceSource.SEARCH_STATE)
    assert whole.places == direct.places
    assert whole.raw_count == 5


def test_nested_envelope_two_levels() -> None:
    inner = json.dumps([None, raw_fixture(AUSTIN)])
    outer = json.dumps({"wrapper": ")]}'\n" + inner + " " * 1_000})
    assert len(names(outer)) == 5


def test_embedded_search_prefers_longest_string() -> None:
    small_root: list[object] = [None] * 72
    small_root[64] = [[None, first_business("search_state_dhaka.txt")]]
    small = encode(small_root)
    big = raw_fixture(AUSTIN)
    state = [small + " " * (len(big) - len(small) - 10), big]
    assert names(json.dumps(state))[0] == "Dear Diary Coffee"


def place_state(business: list[object]) -> list[object]:
    root: list[object] = [None] * 10
    root[6] = business
    return root


def test_place_root6_and_fallback() -> None:
    business = first_business()
    result = make_parser().parse_place(encode(place_state(business)))
    assert [p.name for p in result.places] == ["Dear Diary Coffee"]
    assert result.places[0].source is PlaceSource.PLACE_STATE
    assert result.raw_count == 1
    assert dict(result.fallback_hits) == {}
    assert not any(w.startswith("raw_count") for w in result.warnings)
    moved: list[object] = [None] * 10
    moved[7] = business
    drifted = make_parser().parse_place(encode(moved))
    assert [p.name for p in drifted.places] == ["Dear Diary Coffee"]
    assert drifted.fallback_hits["_locator"] == 1


def test_place_returns_first_record_only() -> None:
    root = root_of(AUSTIN)
    result = make_parser().parse_place(encode(root), source=PlaceSource.DETAIL_RPC)
    assert [p.name for p in result.places] == ["Dear Diary Coffee"]
    assert result.places[0].source is PlaceSource.DETAIL_RPC
    assert "truncated:records" not in result.warnings


def test_place_whole_state_uses_root_3_6() -> None:
    payload = encode(place_state(first_business()))
    state: list[object] = [None, None, None, [None, None, None, None, None, "x", payload]]
    result = make_parser().parse_place(json.dumps(state))
    assert [p.name for p in result.places] == ["Dear Diary Coffee"]
    assert dict(result.fallback_hits) == {}


def test_place_whole_state_longest_string_counts_locator() -> None:
    payload = encode(place_state(first_business()))
    state: list[object] = [None, [None, payload]]
    result = make_parser().parse_place(json.dumps(state))
    assert [p.name for p in result.places] == ["Dear Diary Coffee"]
    assert result.fallback_hits["_locator"] == 1


def test_place_without_record_is_empty() -> None:
    result = make_parser().parse_place(")]}'\n[null, [1, 2, 3]]")
    assert result.places == ()
    assert result.raw_count == 0
    assert result.warnings == ("no_records",)


def test_small_payload_without_records_is_empty() -> None:
    result = make_parser().parse_search(")]}'\n" + json.dumps([["homepage"], None, [1, 2]]))
    assert result.places == ()
    assert result.warnings == ("no_records", "raw_count:0")


def test_large_payload_without_records_raises() -> None:
    raw = ")]}'\n" + json.dumps([["x" * 150_000]])
    with pytest.raises(FormatChanged, match="no_records_in_large_payload"):
        make_parser().parse_search(raw)


def test_past_end_page_is_clean_empty() -> None:
    assert parse_fixture("search_past_end_austin_offset200.txt").places == ()


def test_fetched_at_read_once_from_clock() -> None:
    clock = FakeClock()
    result = GooglePlaceParser(clock).parse_search(raw_fixture(AUSTIN))
    assert {p.fetched_at for p in result.places} == {clock.now()}
