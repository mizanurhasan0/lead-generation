import pytest
from pydantic import ValidationError

from leadatlas.domain import AREAS, LeadBoardQuery, area_by_key
from leadatlas.domain.typed_text import closest, normal, words


def test_every_area_has_a_unique_key_and_alias_and_a_centre_in_greater_dhaka() -> None:
    keys = [area.key for area in AREAS]
    assert len(keys) == len(set(keys))
    aliases = [alias for area in AREAS for alias in area.aliases]
    assert len(aliases) == len(set(aliases)), "one spelling must name one area"
    for area in AREAS:
        assert 23.5 < area.lat < 24.1
        assert 90.1 < area.lng < 90.6
        assert 0 < area.radius_km <= 5
        assert area.aliases
        assert area_by_key(area.key) is area


def test_an_unknown_key_is_no_area() -> None:
    assert area_by_key("atlantis") is None


def test_text_is_made_uniform() -> None:
    assert normal("MIRPUR ১০") == "mirpur 10"
    assert normal("গু‍লশান") == "গুলশান"
    assert words("Mirpur-10, Gulshan2") == ("mirpur", "10", "gulshan", "2")
    assert words("গুলশানে ফার্মেসি।") == ("গুলশানে", "ফার্মেসি")


@pytest.mark.parametrize(
    ("word", "expected"),
    [("gulshn", "gulshan"), ("motijil", "motijheel"), ("gulshan", "gulshan"), ("bad", None)],
)
def test_closest_corrects_only_near_misspellings(word: str, expected: str | None) -> None:
    assert closest(word, frozenset({"gulshan", "motijheel", "banani"})) == expected


def test_closest_leaves_bangla_and_short_words_alone() -> None:
    assert closest("গুলশন", frozenset({"গুলশান"})) is None
    assert closest("wri", frozenset({"wari"})) is None


def test_a_query_takes_areas_as_one_value_and_measures_from_the_first() -> None:
    query = LeadBoardQuery.model_validate({"areas": "gulshan, banani,gulshan"})
    assert query.areas == ("gulshan", "banani")
    gulshan = area_by_key("gulshan")
    assert gulshan is not None
    assert query.reference == (gulshan.lat, gulshan.lng)
    point = LeadBoardQuery(areas=("gulshan",), near_lat=23.8, near_lng=90.4)
    assert point.reference == (23.8, 90.4)
    assert LeadBoardQuery().reference is None


@pytest.mark.parametrize(
    "values",
    [
        {"areas": "atlantis"},
        {"near_lat": 23.8},
        {"has_website": True, "no_website": True},
        {"areas": "gulshan,banani,uttara,mirpur"},
        {"near_lat": 123.0, "near_lng": 90.0},
    ],
)
def test_an_inconsistent_query_is_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LeadBoardQuery.model_validate(values)
