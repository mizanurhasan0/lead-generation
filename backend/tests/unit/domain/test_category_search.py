import re

import pytest

from leadatlas.domain import understand_category


def matches(phrase: str, category: str) -> bool:
    """The rule as the board applies it, with Python's word boundaries."""
    for group in understand_category(phrase):
        starts = all(re.search(rf"\b{re.escape(w)}", category) for w in group.starts) and all(
            re.search(rf"\b{re.escape(w)}(?:s|es)?\b", category) for w in group.words
        )
        terms = "|".join(map(re.escape, group.any_of))
        phrase_hit = not terms or re.search(rf"\b(?:{terms})(?:s|es)?\b", category)
        if starts and phrase_hit:
            return True
    return False


@pytest.mark.parametrize(
    ("typed", "category"),
    [
        ("restaurant", "thai restaurant"),
        ("Restaurants", "restaurant"),
        ("resturant", "fast food restaurant"),
        ("restaurent", "restaurant"),
        ("রেস্টুরেন্ট", "restaurant"),
        ("software firm", "software development"),
        ("software company", "information technology company"),
        ("IT firm", "it service and computer repair"),
        ("সফটওয়্যার", "software development"),
        ("pharmacies", "pharmacy"),
        ("chinese restaurant", "chinese restaurant"),
        ("beauty parlour", "beauty salon"),
        ("law firm", "legal service"),
        ("cafe, bakery", "bakery"),
        ("florist", "florist"),
        ("resta", "restaurant"),
        ("shop", "coffee shop"),
        ("software developer", "software development"),
        ("software development", "information technology company"),
        ("web developer", "web designer"),
        ("beauty salon", "barber"),
        ("hotel and restaurant", "restaurant"),
        ("hotel & restaurant", "hotel"),
        ("cafe and bakery", "cafe"),
        ("bar and grill restaurant", "bar and grill restaurant"),
        ("car wash", "car wash"),
        ("movies", "movie theater"),
        ("ads", "advertising agency"),
        ("\u0997\u09be\u09dc\u09bf", "car dealer"),
        ("\u0997\u09be\u09a1\u09bc\u09bf", "car dealer"),
    ],
)
def test_plain_words_find_the_category(typed: str, category: str) -> None:
    assert matches(typed, category)


@pytest.mark.parametrize(
    ("typed", "category"),
    [
        ("chinese restaurant", "thai restaurant"),
        ("bar", "barber"),
        ("it", "italian restaurant"),
        ("car", "carpet store"),
        ("spa", "space agency"),
        ("tutor", "travel and tour"),
        ("paint", "printing service"),
        ("software firm", "law firm"),
        ("software developer", "home developer"),
        ("painting", "printing service"),
        ("welding", "wedding planning"),
        ("commuter", "computer store"),
    ],
)
def test_a_word_does_not_find_an_unrelated_category(typed: str, category: str) -> None:
    assert not matches(typed, category)


@pytest.mark.parametrize("typed", ["", "   ", "!!!", ",,"])
def test_no_words_means_nothing_understood(typed: str) -> None:
    assert understand_category(typed) == ()
