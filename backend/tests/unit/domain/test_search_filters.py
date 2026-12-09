import pytest

from leadatlas.domain import IntentPart, SearchIntent, understand_search


def labels(intent: SearchIntent) -> dict[IntentPart, str]:
    return {u.part: u.label for u in intent.understood}


@pytest.mark.parametrize(
    ("line", "rating"),
    [
        ("4 star restaurant", 4.0),
        ("restaurant 4 star er upore", 4.0),
        ("rating 4.5 cafe", 4.5),
        ("\u09ea.\u09eb তারকা রেস্টুরেন্ট", 4.5),
        ("cafe with at least 3 stars", 3.0),
        ("best rated clinic", None),
        ("9 star hotel", None),
    ],
)
def test_a_number_next_to_a_rating_word_is_a_minimum_rating(
    line: str, rating: float | None
) -> None:
    intent = understand_search(line)
    assert intent.min_rating == rating
    if rating is not None:
        assert labels(intent)[IntentPart.RATING] == f"Rating {rating:g}+"


@pytest.mark.parametrize(
    ("line", "reviews"),
    [
        ("pharmacy with at least 100 reviews", 100),
        ("50+ reviews cafe", 50),
        ("salon 20 review er beshi", 20),
        ("popular cafe", None),
    ],
)
def test_a_number_next_to_a_review_word_is_a_minimum_count(line: str, reviews: int | None) -> None:
    intent = understand_search(line)
    assert intent.min_reviews == reviews
    if reviews is not None:
        assert intent.category is not None
        assert "review" not in intent.category


def test_a_number_without_its_word_stays_an_area() -> None:
    intent = understand_search("mirpur 10 restaurant")
    assert (intent.areas, intent.min_rating, intent.min_reviews) == (("mirpur-10",), None, None)


@pytest.mark.parametrize(
    "line", ["mobile number ache emon salon", "মোবাইল নম্বর আছে ফার্মেসি", "salon with mobile number"]
)
def test_mobile_number_asks_for_a_mobile_phone(line: str) -> None:
    intent = understand_search(line)
    assert intent.mobile_only is True
    assert intent.category in {"salon", "ফার্মেসি"}


def test_a_mobile_shop_stays_a_kind() -> None:
    intent = understand_search("mobile shop in uttara")
    assert (intent.mobile_only, intent.category) == (False, "mobile shop")


def test_no_mobile_number_is_reported_as_not_used() -> None:
    intent = understand_search("salon mobile number nai")
    assert intent.mobile_only is False
    assert intent.ignored == ("mobile number nai",)


@pytest.mark.parametrize(
    "line", ["facebook ache website nai restaurant", "fb page wala boutique", "cafe with instagram"]
)
def test_a_social_page_wish(line: str) -> None:
    intent = understand_search(line)
    assert intent.has_social is True
    assert intent.category in {"restaurant", "boutique", "cafe"}


def test_facebook_ache_website_nai_reads_both_wishes() -> None:
    intent = understand_search("facebook ache website nai restaurant")
    assert (intent.has_social, intent.has_website) == (True, False)


def test_a_bare_facebook_stays_in_the_kind() -> None:
    intent = understand_search("facebook marketing agency")
    assert intent.has_social is False
    assert intent.category == "facebook marketing agency"


def test_no_facebook_is_reported_as_not_used() -> None:
    assert understand_search("cafe facebook nai").ignored == ("facebook nai",)


@pytest.mark.parametrize(
    ("line", "names"),
    [
        ("restaurant except kfc and pizza hut", ("kfc", "pizza hut")),
        ("pizza hut and kfc chara restaurant", ("pizza hut", "kfc")),
        ("কেএফসি বাদে রেস্টুরেন্ট", ("কেএফসি",)),
        ("restaurant without kfc in gulshan", ("kfc",)),
    ],
)
def test_names_to_leave_out(line: str, names: tuple[str, ...]) -> None:
    intent = understand_search(line)
    assert intent.exclude == names
    assert intent.category in {"restaurant", "রেস্টুরেন্ট"}


def test_without_a_contact_is_a_wish_not_a_name() -> None:
    intent = understand_search("restaurant without website")
    assert (intent.exclude, intent.has_website) == ((), False)


def test_a_leave_out_word_with_nothing_to_leave_out_is_not_used() -> None:
    intent = understand_search("restaurant not in gulshan")
    assert (intent.category, intent.areas, intent.ignored) == ("restaurant", ("gulshan",), ("not",))


def test_every_limit_in_one_line() -> None:
    intent = understand_search(
        "4 star restaurant in banani with 100+ reviews mobile number ache fb page ache except kfc"
    )
    assert intent.category == "restaurant"
    assert intent.areas == ("banani",)
    assert (intent.min_rating, intent.min_reviews) == (4.0, 100)
    assert (intent.mobile_only, intent.has_social, intent.exclude) == (True, True, ("kfc",))
