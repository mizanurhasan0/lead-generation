import pytest

from leadatlas.domain import IntentPart, LeadBoardSort, SearchIntent, understand_search


def parts(intent: SearchIntent) -> dict[IntentPart, list[str]]:
    found: dict[IntentPart, list[str]] = {}
    for piece in intent.understood:
        found.setdefault(piece.part, []).append(piece.label)
    return found


def test_a_banglish_line_with_a_typo_reads_as_kind_area_and_no_website() -> None:
    intent = understand_search("gulshan e resturant jader website nai")
    assert intent.category == "resturant"
    assert intent.areas == ("gulshan",)
    assert intent.has_website is False
    assert parts(intent) == {
        IntentPart.KIND: ["restaurant"],
        IntentPart.AREA: ["Gulshan"],
        IntentPart.WEBSITE: ["No website"],
    }
    assert intent.text is None


def test_a_bangla_line_with_bangla_digits_finds_the_numbered_area() -> None:
    intent = understand_search("মিরপুর ১০ এ ফার্মেসি")
    assert intent.areas == ("mirpur-10",)
    assert intent.category == "ফার্মেসি"


def test_nearest_with_a_misspelt_kind_sorts_by_distance() -> None:
    intent = understand_search("nearest sofware firm in dhaka")
    assert intent.near
    assert intent.sort is LeadBoardSort.DISTANCE
    assert intent.areas == ()
    assert parts(intent)[IntentPart.KIND] == ["software firm"]


@pytest.mark.parametrize(
    ("line", "areas"),
    [
        ("restaurant in Gulshan-2", ("gulshan-2",)),
        ("mirpur10 clinic", ("mirpur-10",)),
        ("clinic mirpur 1", ("mirpur-1",)),
        ("clinic mirpur", ("mirpur",)),
        ("dhanmondite coaching center", ("dhanmondi",)),
        ("গুলশানে রেস্টুরেন্ট", ("gulshan",)),
        ("pharmacy motijil", ("motijheel",)),
        ("cafe in banani and gulshan", ("banani", "gulshan")),
        ("school near new market", ("new-market",)),
        ("restaurant", ()),
    ],
)
def test_areas_are_found_however_they_are_written(line: str, areas: tuple[str, ...]) -> None:
    assert understand_search(line).areas == areas


@pytest.mark.parametrize(
    ("line", "website", "phone", "email"),
    [
        ("restaurant without website", False, None, None),
        ("restaurant no website", False, None, None),
        ("restaurant website chara", False, None, None),
        ("রেস্টুরেন্ট যাদের ওয়েবসাইট নেই", False, None, None),
        ("restaurant with website", True, None, None),
        ("restaurant website ache", True, None, None),
        ("pharmacy with phone and email", None, True, True),
        ("phone number ache emon pharmacy", None, True, None),
        ("clinic with mobile number", None, True, None),
        ("no website but has email", False, None, True),
        ("website ache kintu email nai", True, None, None),
    ],
)
def test_contact_wishes_read_in_both_directions(
    line: str, website: bool | None, phone: bool | None, email: bool | None
) -> None:
    intent = understand_search(line)
    assert (intent.has_website, intent.has_phone, intent.has_email) == (website, phone, email)


def test_a_website_word_without_a_wish_stays_a_kind() -> None:
    intent = understand_search("website design company")
    assert intent.has_website is None
    assert intent.category == "website design company"


def test_asking_for_leads_without_a_phone_is_reported_as_not_used() -> None:
    intent = understand_search("restaurant without phone")
    assert intent.has_phone is None
    assert intent.ignored == ("without phone",)
    assert intent.category == "restaurant"


@pytest.mark.parametrize(
    ("line", "sort"),
    [
        ("best clinic", LeadBoardSort.RATING),
        ("popular hotel", LeadBoardSort.REVIEWS),
        ("popular hotels near me", LeadBoardSort.DISTANCE),
        ("কাছাকাছি ফার্মেসি", LeadBoardSort.DISTANCE),
        ("clinic", None),
    ],
)
def test_order_words(line: str, sort: LeadBoardSort | None) -> None:
    intent = understand_search(line)
    assert intent.sort is sort
    assert intent.category is not None
    assert "popular" not in intent.category


def test_unknown_words_are_a_name_search() -> None:
    intent = understand_search("Star Kabab banani")
    assert intent.text == "star kabab"
    assert intent.category is None
    assert intent.areas == ("banani",)


def test_commas_keep_kinds_apart() -> None:
    assert understand_search("cafe, bakery in dhanmondi").category == "cafe, bakery"


def test_a_joining_word_left_behind_by_an_area_is_dropped() -> None:
    assert understand_search("gulshan and restaurant").category == "restaurant"


@pytest.mark.parametrize("line", ["", "   ", "!!!", "in the", "দেখাও"])
def test_a_line_without_meaning_asks_for_nothing(line: str) -> None:
    assert understand_search(line) == SearchIntent()


def test_reading_is_the_same_every_time_and_reports_typed_words() -> None:
    line = "Nearest SOFWARE firm, Gulshan-1, no website"
    first, second = understand_search(line), understand_search(line)
    assert first == second
    typed = {piece.part: piece.typed for piece in first.understood}
    assert typed[IntentPart.AREA] == "gulshan 1"
    assert typed[IntentPart.WEBSITE] == "no website"
