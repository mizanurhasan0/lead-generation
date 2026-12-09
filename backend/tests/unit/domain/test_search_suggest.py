import pytest

from leadatlas.domain import suggest


def labels(line: str) -> list[str]:
    return [s.label for s in suggest(line)]


def test_an_area_is_finished_and_the_rest_of_the_line_kept() -> None:
    first = suggest("restaurant in gul")[0]
    assert (first.label, first.kind, first.line) == ("Gulshan", "area", "restaurant in Gulshan ")


def test_a_numbered_area_is_finished_from_its_last_two_words() -> None:
    assert labels("mirpur 1")[:2] == ["Mirpur 10", "Mirpur 11"]
    assert suggest("mirpur 1")[0].line == "Mirpur 10 "


def test_kinds_are_suggested_after_areas() -> None:
    assert labels("phar") == ["pharmacy"]
    assert labels("ফার্ম") == ["ফার্মগেট", "ফার্মেসি"]


@pytest.mark.parametrize("line", ["", "   ", "g", "gulshan ", "zzzz"])
def test_nothing_is_suggested_for_a_finished_word_or_one_letter(line: str) -> None:
    assert suggest(line) == ()


def test_suggestions_are_few_and_unique() -> None:
    found = labels("mirpur")
    assert len(found) == len(set(found)) <= 8
