from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from leadatlas.domain import OpenDataUnavailable, PhoneLineType
from leadatlas.opendata import ReadStats, read_batches
from tests.unit.opendata.samples import feature, parser


def test_parses_every_field() -> None:
    place = parser().parse_line(feature())
    assert place is not None
    assert (place.source_id, place.name) == ("a1", "Sample Kitchen")
    assert place.category == "thai restaurant"
    assert place.category_path == "food and drink > restaurant > thai restaurant"
    assert place.address == "12 Road 7, Dhaka"
    assert place.phone is not None
    assert (place.phone.e164, place.phone.line_type) == ("+8801712345678", PhoneLineType.MOBILE)
    assert place.email == "hello@sample.example"
    assert place.website_url is None
    assert place.social_url == "https://www.facebook.com/12345"


def test_social_page_listed_as_website_is_not_a_website() -> None:
    line = feature(websites=["https://www.instagram.com/sample", "https://sample.com.bd/"])
    place = parser().parse_line(line)
    assert place is not None
    assert place.website_url == "https://sample.com.bd/"
    assert place.social_url == "https://www.instagram.com/sample"


def test_hostile_and_missing_values_become_unknown() -> None:
    line = feature(
        phones=["not a phone", 7],
        emails=["a@b", "x y@z.example"],
        websites=["javascript:alert(1)"],
        socials="https://facebook.com/x",
        addresses=[],
        taxonomy=None,
        names={"primary": "  Two\nLines\u0000 "},
    )
    place = parser().parse_line(line)
    assert place is not None
    assert place.name == "Two Lines"
    assert (place.phone, place.email, place.website_url, place.social_url) == (None,) * 4
    assert (place.category, place.address) == (None, None)


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        "[]",
        feature(names={}),
        feature(operating_status="permanently_closed"),
        feature(at=(500, 23)),
    ],
)
def test_unusable_records_are_skipped(line: str) -> None:
    assert parser().parse_line(line) is None


@pytest.mark.parametrize("value", [7, -0.1, float("nan"), True, "0.9", None])
def test_a_confidence_outside_zero_to_one_is_unknown(value: object) -> None:
    place = parser().parse_line(feature(confidence=value))
    assert place is not None
    assert place.confidence is None


def test_batches_drop_repeated_ids_and_same_name_with_same_phone(tmp_path: Path) -> None:
    lines = [
        feature("a1"),
        feature("a1", phones=["+8801912345678"]),
        feature("a2", names={"primary": "sample  KITCHEN!"}),
        feature("a3", names={"primary": "Other"}),
        feature("a4", phones=[]),
        feature("a5", phones=[]),
    ]
    path = tmp_path / "places.geojsonseq"
    path.write_text("".join(lines), encoding="utf-8")
    batches = list(read_batches(path, parser(), size=2))
    assert [[p.source_id for p in b] for b in batches] == [["a1", "a3"], ["a4", "a5"]]


def test_unreadable_file_is_reported(tmp_path: Path) -> None:
    with pytest.raises(OpenDataUnavailable):
        list(read_batches(tmp_path / "missing", parser()))


def write(tmp_path: Path, *lines: str | bytes) -> Path:
    path = tmp_path / "places.geojsonseq"
    path.write_bytes(b"".join(x.encode() if isinstance(x, str) else x for x in lines))
    return path


def ids(path: Path, stats: ReadStats | None = None) -> list[str]:
    return [p.source_id for b in read_batches(path, parser(), stats=stats) for p in b]


def test_branches_sharing_a_hotline_are_all_kept(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        feature("gulshan", at=(90.41, 23.79)),
        feature("dhanmondi", at=(90.37, 23.74)),
        feature("next-door", at=(90.41, 23.7901)),
    )
    assert ids(path) == ["gulshan", "dhanmondi"]


def test_a_repeat_that_adds_a_contact_is_kept(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        feature("a1"),
        feature("a2", websites=["https://sample.com.bd/"]),
        feature("a3", emails=["other@sample.example"]),
        feature("a4", emails=[], socials=[]),
    )
    assert ids(path) == ["a1", "a2", "a3"]


def test_a_repeat_that_is_better_is_kept(tmp_path: Path) -> None:
    other_address = [{"freeform": "99 Road 1", "locality": "Dhaka"}]
    path = write(
        tmp_path,
        feature("a1", confidence=0.4, taxonomy=None),
        feature("a2", confidence=0.4, taxonomy=None),
        feature("a3", confidence=0.9, taxonomy=None),
        feature("a4", confidence=0.4),
        feature("a5", confidence=0.4, taxonomy=None, addresses=other_address),
    )
    assert ids(path) == ["a1", "a3", "a4", "a5"]


def test_punctuation_only_names_are_not_repeats_of_each_other(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        feature("a1", names={"primary": "!!!"}),
        feature("a2", names={"primary": "???"}),
    )
    assert ids(path) == ["a1", "a2"]


@pytest.mark.parametrize("status", [{}, [], 7])
def test_a_strange_operating_status_does_not_abort(status: object) -> None:
    assert parser().parse_line(feature(operating_status=status)) is not None


@pytest.mark.parametrize("bad", ["\x00", "\ud800"])
def test_values_postgres_cannot_hold_are_cleaned_or_dropped(bad: str) -> None:
    line = feature(
        f"id{bad}1",
        names={"primary": f"Na{bad}me"},
        emails=[f"a{bad}b@sample.example", "ok@sample.example"],
        websites=[f"https://sample{bad}.com.bd/", f"https://sample.com.bd/{bad}"],
        socials=[f"https://facebook.com/{bad}"],
        addresses=[{"freeform": f"Road{bad}7", "country": f"B{bad}"}],
        taxonomy={"primary": f"ca{bad}fe"},
    )
    place = parser().parse_line(line)
    assert place is not None
    assert place.email == "ok@sample.example"
    assert (place.website_url, place.social_url) == (None, None)
    place.model_dump_json().encode("utf-8")
    assert "\\u0000" not in place.model_dump_json()


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=8), inner),
    max_leaves=8,
)
_FIELDS = (
    "names", "taxonomy", "categories", "addresses", "phones", "emails", "websites", "socials",
    "confidence", "operating_status", "basic_category", "id",
)  # fmt: skip


@settings(max_examples=150, deadline=None)
@given(field=st.sampled_from(_FIELDS), value=_JSON)
def test_no_field_value_makes_the_parser_raise(field: str, value: object) -> None:
    parser().parse_line(feature("a1", **{field: value}))


@pytest.mark.parametrize(
    ("stated", "stored"), [(True, None), (None, None), ("0.9", None), (0, 0.0), (0.4, 0.4)]
)
def test_confidence_is_unknown_unless_a_number(stated: object, stored: float | None) -> None:
    place = parser().parse_line(feature(confidence=stated))
    assert place is not None
    assert place.confidence == stored


def test_unusable_lines_are_counted_and_do_not_abort(tmp_path: Path) -> None:
    long_line = b"x" * 2_500_000 + b"\n"
    path = write(
        tmp_path,
        feature("a1"),
        long_line,
        b"\xff\xfe not utf-8\n",
        "\n",
        feature("a2", names={"primary": "Other"}),
        feature("a3", operating_status="closed"),
        feature("a4", names={"primary": "Third"}),
        "not json\n",
    )
    stats = ReadStats()
    assert ids(path, stats) == ["a1", "a2", "a4"]
    assert (stats.lines, stats.skipped) == (7, 3)
    assert ids(path, stats) == ["a1", "a2", "a4"]  # a retried transaction counts again
    assert (stats.lines, stats.skipped) == (7, 3)


def test_a_line_over_the_limit_is_not_parsed(tmp_path: Path) -> None:
    huge = feature("big", padding="x" * 1_100_000)
    assert ids(write(tmp_path, huge, feature("a1", names={"primary": "B"}))) == ["a1"]


def test_a_mostly_unusable_file_is_refused(tmp_path: Path) -> None:
    path = write(tmp_path, feature("a1"), "junk\n", "junk\n")
    with pytest.raises(OpenDataUnavailable, match="2 of 3"):
        ids(path)
