"""The path table: structure, null-safe access, privacy and the resolution algorithm (02 §1)."""

import ast
from pathlib import Path

import pytest

from leadatlas.domain import Address, Place, PlaceIds
from leadatlas.maps import paths
from leadatlas.maps.parser_normalize import text
from leadatlas.maps.parser_resolve import resolve
from leadatlas.maps.parser_types import (
    MISSING,
    Anchor,
    Candidate,
    FieldRule,
    ParserLimits,
    PayloadKind,
    RecordCtx,
    dig,
)
from leadatlas.maps.paths import NEVER_READ_SLOTS, PATH_TABLE

MAPS_SRC = Path(paths.__file__).resolve().parent
PARSER_FILES = sorted(MAPS_SRC.glob("parser*.py"))


def ctx(business: list[object], name: str | None = "Cafe") -> RecordCtx:
    return RecordCtx(business=business, root=None, kind=PayloadKind.SEARCH, name=name)


def rule_for(field: str) -> FieldRule[object]:
    return next(rule for rule in PATH_TABLE if rule.field == field)


def test_dig_is_null_safe() -> None:
    node: list[object] = [0, [1, [2, None]], "text"]
    assert dig(node, (1, 1, 0)) == 2
    assert dig(node, (1, 1, 1)) is None
    assert dig(node, (5,)) is MISSING
    assert dig(node, (2, 0)) is MISSING
    assert dig(node, (-1,)) is MISSING
    assert dig(node, (1, 1, 1, 0)) is MISSING
    assert dig({"a": 1}, (0,)) is MISSING
    assert dig(node, ()) is node


def test_no_rule_reads_owner_slots() -> None:
    for rule in PATH_TABLE:
        for candidate in rule.candidates:
            if candidate.anchor is Anchor.BUSINESS and candidate.path:
                assert candidate.path[0] not in NEVER_READ_SLOTS, rule.field


def _literal_subscripts(source: str) -> list[int]:
    """Line numbers of ``x[<int>]`` subscripts (slices such as ``x[1:]`` are not counted)."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Subscript):
            continue
        index = node.slice
        if isinstance(index, ast.UnaryOp):
            index = index.operand
        if isinstance(index, ast.Constant) and type(index.value) is int:
            lines.append(node.lineno)
    return sorted(lines)


def test_index_literals_only_in_path_table() -> None:
    offenders = {
        path.name: found
        for path in PARSER_FILES
        if (found := _literal_subscripts(path.read_text(encoding="utf-8")))
    }
    assert len(PARSER_FILES) >= 6
    assert offenders == {}
    assert _literal_subscripts("x = root[64][0]\ny = items[1:]\nz = a[-1]") == [1, 1, 3]


def test_table_covers_every_parsed_place_field_once() -> None:
    expected = set(Place.model_fields) - {"ids", "address", "source", "fetched_at"}
    expected |= {f"ids.{name}" for name in PlaceIds.model_fields}
    expected |= {f"address.{name}" for name in Address.model_fields}
    fields = [rule.field for rule in PATH_TABLE]
    assert len(fields) == len(set(fields))
    assert set(fields) == expected


def test_table_resolves_name_and_ids_first() -> None:
    first = [rule.field for rule in PATH_TABLE[:4]]
    assert first == ["name", "ids.data_id", "ids.place_id", "ids.cid"]


def test_removed_dead_paths_are_absent() -> None:
    """Spike S1 proved these paths dead or wrong; they must not come back (D:S6)."""
    dead = {(34, 1), (34, 4, 4), (88, 0), (183, 2, 2, 0), (171, 0), (166,)}
    used = {c.path for rule in PATH_TABLE for c in rule.candidates}
    assert not dead & used


def test_dense_fields() -> None:
    dense = {rule.field for rule in PATH_TABLE if rule.dense}
    assert dense == {
        "name",
        "ids.data_id",
        "ids.place_id",
        "location",
        "primary_category",
        "categories",
    }


def test_primary_path_wins_no_fallback_hit() -> None:
    business: list[object] = [None] * 8
    business[7] = ["https://example.com/", "example.org"]
    outcome = resolve(rule_for("website_url"), ctx(business), {}, ParserLimits())
    assert outcome.value == "https://example.com/"
    assert not outcome.fallback
    assert not outcome.canary


def test_fallback_path_counts_hit() -> None:
    business: list[object] = [None] * 8
    business[7] = [None, "example.org"]
    outcome = resolve(rule_for("website_url"), ctx(business), {}, ParserLimits())
    assert outcome.value == "http://example.org/"
    assert outcome.fallback


def test_validator_rejection_falls_through() -> None:
    business: list[object] = [None] * 244
    business[183] = [None, [None, None, None, None, None, None, "United States"]]
    business[243] = "us"
    outcome = resolve(rule_for("address.country_code"), ctx(business), {}, ParserLimits())
    assert outcome.value == "US"
    assert outcome.fallback
    assert not outcome.canary


def test_all_candidates_invalid_emits_canary() -> None:
    business: list[object] = [None] * 5
    business[4] = [None] * 7 + [7.3]
    outcome = resolve(rule_for("rating"), ctx(business), {}, ParserLimits())
    assert outcome.value is None
    assert outcome.canary


def test_missing_value_is_not_a_canary() -> None:
    outcome = resolve(rule_for("rating"), ctx([]), {}, ParserLimits())
    assert outcome == type(outcome)(value=None)


def test_scan_takes_first_valid_string() -> None:
    business: list[object] = [None] * 76
    entry = [4, None, [[["vendor.com"], [None, None, ["/url?q=https://order.example.com/x"]]]]]
    business[75] = [[entry]]
    outcome = resolve(rule_for("order_url"), ctx(business), {}, ParserLimits())
    assert outcome.value == "https://order.example.com/x"


def test_order_scan_reads_only_order_entries() -> None:
    business: list[object] = [None] * 76
    entries: list[object] = [
        [1, None, [[["facebook.com"], [None, None, ["https://www.facebook.com/x"]]]]],
        [True, None, ["https://bool.example.com/"]],
        [3, None, ["https://book.example.com/"]],
    ]
    business[75] = [entries]
    outcome = resolve(rule_for("order_url"), ctx(business), {}, ParserLimits())
    assert outcome == type(outcome)(value=None)
    entries.append([4, None, ["https://order.example.com/y"]])
    outcome = resolve(rule_for("order_url"), ctx(business), {}, ParserLimits())
    assert outcome.value == "https://order.example.com/y"


def test_scan_respects_node_budget() -> None:
    business: list[object] = [None] * 76
    business[75] = [[[4, ["filler"] * 50, "https://order.example.com/"]]]
    limits = ParserLimits(scan_max_nodes=20)
    outcome = resolve(rule_for("order_url"), ctx(business), {}, limits)
    assert outcome.value is None
    assert not outcome.canary


def test_candidate_kinds_and_root_anchor() -> None:
    rule: FieldRule[str] = FieldRule(
        "x",
        (Candidate((0,), Anchor.ROOT, kinds=frozenset({PayloadKind.PLACE})),),
        text(10),
    )
    root = ["value"]
    search = RecordCtx([], root, PayloadKind.SEARCH, None)
    place = RecordCtx([], root, PayloadKind.PLACE, None)
    assert resolve(rule, search, {}, ParserLimits()).value is None
    assert resolve(rule, place, {}, ParserLimits()).value == "value"


@pytest.mark.parametrize(
    ("path_value", "expected", "mismatch"),
    [
        (None, "10429534454174427981", False),
        ("10429534454174427981", "10429534454174427981", False),
        (10429534454174427981, "10429534454174427981", False),
        ("123", None, True),
    ],
)
def test_cid_cross_check(path_value: object, expected: str | None, mismatch: bool) -> None:
    root: list[object] = [None] * 26
    root[25] = [None, None, None, [[None] * 13 + [[[[None, path_value]]]]]]
    record = RecordCtx([], root, PayloadKind.PLACE, None)
    resolved: dict[str, object] = {"ids.data_id": "0x8644b5b055cd46fd:0x90bd2653f9c3ab4d"}
    outcome = resolve(rule_for("ids.cid"), record, resolved, ParserLimits())
    assert outcome.value == expected
    assert outcome.mismatch is mismatch
    assert not outcome.fallback


def test_derived_value_used_without_candidates() -> None:
    resolved: dict[str, object] = {"ids.cid": "42"}
    outcome = resolve(rule_for("maps_url"), ctx([]), resolved, ParserLimits())
    assert outcome.value == "https://www.google.com/maps?cid=42"
    assert resolve(rule_for("maps_url"), ctx([]), {}, ParserLimits()).value is None
