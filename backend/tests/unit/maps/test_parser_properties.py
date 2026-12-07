"""Property tests: malformed input never escapes as anything but ``FormatChanged`` (02 §2.8)."""

import copy
import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from leadatlas.domain import FormatChanged, ParseResult
from leadatlas.maps.parser_normalize import unwrap_url
from leadatlas.maps.parser_shapes import hours
from leadatlas.maps.parser_types import PayloadKind, RecordCtx
from leadatlas.maps.parser_validators import hours_ok, public_http_url
from tests.unit.maps.test_parser_support import encode, make_parser, records_of, root_of

SETTINGS = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
CTX = RecordCtx(business=[], root=None, kind=PayloadKind.SEARCH, name=None)

json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**70), max_value=2**70)
    | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=40),
    lambda children: (
        st.lists(children, max_size=6) | st.dictionaries(st.text(max_size=5), children, max_size=4)
    ),
    max_leaves=40,
)


def parse_both(raw: str) -> list[ParseResult]:
    """Run both parser methods; ``FormatChanged`` is the only allowed exception."""
    results = []
    parser = make_parser()
    for method in (parser.parse_search, parser.parse_place):
        try:
            results.append(method(raw))
        except FormatChanged:
            continue
    return results


def check(result: ParseResult) -> None:
    assert result.raw_count >= len(result.places)
    assert list(result.warnings) == sorted(set(result.warnings))
    assert all(count >= 1 for count in result.fallback_hits.values())
    keys = [p.ids.dedup_key() for p in result.places]
    assert None not in keys
    assert len(keys) == len(set(keys))


@SETTINGS
@given(st.text(max_size=300))
def test_arbitrary_text_never_crashes(raw: str) -> None:
    for result in parse_both(raw):
        check(result)


@SETTINGS
@given(json_values, st.sampled_from(["", ")]}'\n", ")]}'", "\ufeff )]}'\n"]))
def test_arbitrary_json_never_crashes(value: object, prefix: str) -> None:
    for result in parse_both(prefix + json.dumps(value)):
        check(result)


@SETTINGS
@given(
    st.integers(min_value=0, max_value=4),
    st.lists(st.tuples(st.integers(min_value=0, max_value=259), json_values), max_size=8),
)
def test_damaged_fixture_records_never_crash(record: int, damage: list[tuple[int, object]]) -> None:
    root = root_of("search_state_austin.txt")
    business = records_of(root)[record]
    for slot, value in damage:
        business[slot] = copy.deepcopy(value)
    results = parse_both(encode(root))
    search = make_parser().parse_search(encode(root))
    check(search)
    assert len(search.places) >= 4
    for result in results:
        check(result)


@SETTINGS
@given(st.lists(json_values, max_size=10))
def test_hours_normalizer_total(raw: list[object]) -> None:
    result = hours(raw, CTX)
    if result is not None:
        assert 1 <= len(result) <= 7
        assert all(1 <= len(slots) <= 6 for slots in result.values())
        hours_ok(result)


@SETTINGS
@given(st.one_of(st.text(max_size=200), json_values))
def test_unwrap_url_total(raw: object) -> None:
    for allow_bare in (True, False):
        result = unwrap_url(raw, allow_bare=allow_bare)
        if result is not None:
            assert public_http_url(result)
