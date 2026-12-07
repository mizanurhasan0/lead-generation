"""Golden tests: every captured Google fixture parses to hand-checked values (02 §12)."""

import pytest

from leadatlas.domain import Address, GeoPoint, PlaceIds, PlaceParser, PlaceSource, Weekday
from tests.fakes import DEFAULT_START
from tests.unit.maps.test_parser_support import (
    SEARCH_FIXTURES,
    by_name,
    make_parser,
    parse_fixture,
    raw_fixture,
)

EXPECTED_NAMES = {
    "search_state_austin.txt": (
        "Dear Diary Coffee",
        "Mozart's Coffee Roasters",
        "Bennu Coffee",
        "Desnudo Coffee: East Austin",
        "UFO Coffee & Tea",
    ),
    "search_state_dhaka.txt": (
        "Saffron Multicuisine Restaurant",
        "New Food Kitchen",
        "Food Platter Restaurant",
        "Almajlis Arabian Restaurant | مطعم المجلس العربي",
        "Vestro Restaurant",
    ),
    "search_page_austin_offset20.txt": (
        "Idlewild Coffee",
        "Afuga Coffee",
        "Clubroom Coffee + Cocktails",
        "Noble Joe Coffee Co.",
        "Fleet Coffee",
    ),
    "search_page_dhaka_offset20.txt": (
        "Chef's Table - Gulshan 2",
        "Hungry People's",
        "Sushi Express Dhaka",
        "Party Palace Chinese Restaurant & Party Center",
        "Shu Xiang Yuan Chinese Restaurant",
    ),
    "search_last_page_austin_offset140.txt": (
        "Holy Grounds",
        "Cafe 508",
        "La Pâtisserie",
        "Gopuff Kitchen",
        "Queen and King Cafe",
    ),
    "search_state_austin_headless_limited.txt": (
        "Dear Diary Coffee",
        "Bennu Coffee",
        "Desnudo Coffee: East Austin",
        "Praxis Coffee Roasters",
        "UFO Coffee & Tea",
    ),
    "search_page_austin_python_ua_limited.txt": (
        "Praxis Coffee Roasters",
        "Desnudo Coffee: East Austin",
        "Dear Diary Coffee",
        "Klerje Coffee",
        "Prana Café",
    ),
    "search_page_austin_legacy_layout.txt": (
        "Dear Diary Coffee",
        "Mozart's Coffee Roasters",
        "Bennu Coffee",
        "Desnudo Coffee: East Austin",
        "UFO Coffee & Tea",
    ),
}


@pytest.mark.parametrize("name", SEARCH_FIXTURES)
def test_golden_fixture_names_and_counts(name: str) -> None:
    result = parse_fixture(name)
    assert tuple(p.name for p in result.places) == EXPECTED_NAMES[name]
    assert result.raw_count == 5
    assert "raw_count:5" in result.warnings
    for place in result.places:
        assert place.source is PlaceSource.FAST_SEARCH
        assert place.fetched_at == DEFAULT_START
        assert place.ids.dedup_key() == f"pid:{place.ids.place_id}"
        assert place.location is not None
        assert place.primary_category == place.categories[0]


@pytest.mark.parametrize(
    "name", [n for n in SEARCH_FIXTURES if n != "search_page_austin_legacy_layout.txt"]
)
def test_fast_locator_and_raw_count_without_drift(name: str) -> None:
    result = parse_fixture(name)
    assert dict(result.fallback_hits) == {}
    assert result.warnings == ("raw_count:5",)


def test_golden_austin_state_every_field() -> None:
    place = by_name(parse_fixture("search_state_austin.txt"), "Dear Diary Coffee")
    assert place.ids == PlaceIds(
        place_id="ChIJ_UbNVbC1RIYRTavD-VMmvZA",
        cid="10429534454174427981",
        data_id="0x8644b5b055cd46fd:0x90bd2653f9c3ab4d",
    )
    assert place.address == Address(
        full="1212 Chicon St #103, Austin, TX 78702, United States",
        street="1212 Chicon St #103",
        city="Austin",
        postal_code="78702",
        region="Texas",
        country_code="US",
    )
    assert place.location == GeoPoint(lat=30.2743717, lng=-97.7201973)
    assert place.categories == (
        "Coffee shop",
        "Art cafe",
        "Vegan restaurant",
        "Vegetarian restaurant",
    )
    assert place.phone_raw == "+1 512-489-6757"
    assert place.website_url == "https://deardiary.coffee/"
    assert (place.rating, place.review_count) == (4.8, 683)
    assert place.price_level is None
    assert place.hours is not None
    assert list(place.hours) == [
        Weekday.THURSDAY,
        Weekday.FRIDAY,
        Weekday.SATURDAY,
        Weekday.SUNDAY,
        Weekday.MONDAY,
        Weekday.TUESDAY,
        Weekday.WEDNESDAY,
    ]
    assert place.hours[Weekday.THURSDAY] == ("7 AM\u20132 PM",)
    assert place.hours[Weekday.FRIDAY] == ("7 AM\u20137 PM",)
    assert place.status_text == "Closed · Opens 7 AM Fri"
    assert place.timezone == "America/Chicago"
    assert place.plus_code is None
    assert place.description is None
    assert place.reservation_url is None
    # its only order-type entry (code 4) has no link; the Peerspace link is a type-3 entry
    assert place.order_url is None
    assert place.menu_url is None
    assert place.thumbnail_url is not None
    assert place.thumbnail_url.startswith("https://lh3.googleusercontent.com/grass-cs/")
    assert place.maps_url == (
        "https://www.google.com/maps/place/?q=place_id:ChIJ_UbNVbC1RIYRTavD-VMmvZA"
    )
    assert dict(place.attributes) == {
        "Accessibility": (
            "Wheelchair-accessible entrance",
            "Wheelchair-accessible seating",
            "Wheelchair-accessible toilet",
        )
    }


def test_golden_austin_state_other_records() -> None:
    result = parse_fixture("search_state_austin.txt")
    mozart = by_name(result, "Mozart's Coffee Roasters")
    assert mozart.review_count == 11043
    assert mozart.description == (
        "Beans flame-roasted on-site, plus bakery goods, frequent live music & patio "
        "seating on Lake Austin."
    )
    assert mozart.status_text == "Closes soon · 12 AM · Opens 7 AM Fri"
    bennu = by_name(result, "Bennu Coffee")
    assert bennu.hours is not None
    assert set(bennu.hours.values()) == {("Open 24 hours",)}
    desnudo = by_name(result, "Desnudo Coffee: East Austin")
    assert desnudo.phone_raw is None
    assert desnudo.hours is not None
    assert desnudo.hours[Weekday.THURSDAY] == ("Closed",)
    assert desnudo.hours[Weekday.SATURDAY] == ("7:30 AM\u20132:30 PM",)
    assert desnudo.order_url is not None
    assert desnudo.order_url.startswith("https://order.toasttab.com/online/desnudo-coffee")
    ufo = by_name(result, "UFO Coffee & Tea")
    assert (ufo.address.street, ufo.address.postal_code) == ("2307 1/2 Manor Rd", "78722")
    assert ufo.ids.cid == "8594292136260372012"


def test_golden_dhaka_state() -> None:
    result = parse_fixture("search_state_dhaka.txt")
    saffron = by_name(result, "Saffron Multicuisine Restaurant")
    assert saffron.address == Address(
        full="3rd Floor, Tahmid Square, Plot no-13, main road-01, 10 Dhaka-1216, Dhaka 1216",
        street="3rd Floor, Tahmid Square, Plot no-13, main road-01, 10 Dhaka-1216",
        city="Dhaka",
        postal_code="1216",
        region=None,
        country_code="BD",
    )
    assert saffron.phone_raw == "01343-831878"
    assert saffron.timezone == "Asia/Dhaka"
    assert saffron.reservation_url == "https://www.facebook.com/saffronrestaurantbd"
    # the type-1 entry (its Facebook page) is skipped; the type-4 entry is the order link
    assert saffron.order_url is not None
    assert saffron.order_url.startswith("https://www.foodpanda.com.bd/food-ordering?")
    assert saffron.hours is not None
    assert saffron.hours[Weekday.FRIDAY] == ("11 AM\u201311:30 PM",)
    assert dict(saffron.attributes) == {}
    assert saffron.ids.cid == "16723649463259100094"
    assert by_name(result, "New Food Kitchen").website_url is None
    almajlis = by_name(result, "Almajlis Arabian Restaurant | مطعم المجلس العربي")
    # 39 is the address without the name; 18 has the name in the middle (S1)
    assert almajlis.address.full == "2nd Floor, Faisal Tower, 27 North C/A, Dhaka 1212"
    assert almajlis.review_count == 1118
    vestro = by_name(result, "Vestro Restaurant")
    assert vestro.ids.data_id == "0x3755c70012bd5cbf:0xe9b8bf27f1250d2"
    assert vestro.ids.cid == "1052588811551396050"
    assert all(p.address.region is None for p in result.places)


def test_golden_dhaka_page_plus_code_and_social_website() -> None:
    result = parse_fixture("search_page_dhaka_offset20.txt")
    hungry = by_name(result, "Hungry People's")
    assert hungry.plus_code == "QCMJ+3HJ"
    assert hungry.address.full == "QCMJ+3HJ, Dhaka 1212"
    assert hungry.website_url == "https://hungry2peoples.blogspot.com/"
    chef = by_name(result, "Chef's Table - Gulshan 2")
    assert chef.website_url == "https://m.facebook.com/chefstablebd/"
    assert chef.review_count == 10368
    assert chef.categories == ("Restaurant", "Food court")
    shu = by_name(result, "Shu Xiang Yuan Chinese Restaurant")
    assert shu.address.postal_code is None
    assert shu.website_url is None
    assert sum(p.plus_code is not None for p in result.places) == 1


def test_golden_austin_scroll_page() -> None:
    result = parse_fixture("search_page_austin_offset20.txt")
    idlewild = by_name(result, "Idlewild Coffee")
    assert (idlewild.rating, idlewild.review_count) == (5.0, 49)
    assert idlewild.hours is not None
    assert idlewild.hours[Weekday.THURSDAY] == ("Closed",)
    assert by_name(result, "Fleet Coffee").phone_raw == "+1 512-212-7174"


def test_golden_last_page() -> None:
    result = parse_fixture("search_last_page_austin_offset140.txt")
    queen = by_name(result, "Queen and King Cafe")
    assert (queen.rating, queen.review_count) == (1.0, 1)
    assert by_name(result, "Holy Grounds").website_url is None
    assert all(p.hours is None for p in result.places)


def test_golden_headless_limited_view() -> None:
    result = parse_fixture("search_state_austin_headless_limited.txt")
    assert all(p.review_count is None for p in result.places)
    assert all(p.thumbnail_url is None for p in result.places)
    assert all(p.hours is not None and len(p.hours) == 1 for p in result.places)
    dear = by_name(result, "Dear Diary Coffee")
    assert dear.hours == {Weekday.FRIDAY: ("7 AM\u20137 PM",)}
    assert dear.rating == 4.8


def test_golden_python_ua_unwraps_redirect_websites() -> None:
    result = parse_fixture("search_page_austin_python_ua_limited.txt")
    websites = {p.name: p.website_url for p in result.places}
    assert websites == {
        "Praxis Coffee Roasters": "http://www.praxiscoffee.com/",
        "Desnudo Coffee: East Austin": "http://www.desnudocoffee.com/",
        "Dear Diary Coffee": "https://deardiary.coffee/",
        "Klerje Coffee": "https://www.klerjecoffee.com/",
        "Prana Café": "http://www.pranacafe.love/",
    }
    assert all(p.review_count is None for p in result.places)
    assert "website_url" not in result.fallback_hits


def test_golden_legacy_layout_matches_browser_layout() -> None:
    legacy = parse_fixture("search_page_austin_legacy_layout.txt")
    state = parse_fixture("search_state_austin.txt")
    assert dict(legacy.fallback_hits) == {"_locator": 1}
    for old, new in zip(legacy.places, state.places, strict=True):
        assert old.ids == new.ids
        assert old.model_dump(exclude={"thumbnail_url", "order_url"}) == new.model_dump(
            exclude={"thumbnail_url", "order_url"}
        )
    assert all(p.thumbnail_url is None for p in legacy.places)


def test_golden_past_end_page_is_empty() -> None:
    result = parse_fixture("search_past_end_austin_offset200.txt")
    assert result.places == ()
    assert result.raw_count == 0
    assert result.warnings == ("no_records", "raw_count:0")
    assert dict(result.fallback_hits) == {}


def test_source_is_stamped_when_given() -> None:
    result = make_parser().parse_search(
        raw_fixture("search_state_austin.txt"), source=PlaceSource.SEARCH_STATE
    )
    assert {p.source for p in result.places} == {PlaceSource.SEARCH_STATE}


def test_same_record_in_two_payloads_parses_identically() -> None:
    limited = by_name(parse_fixture("search_state_austin_headless_limited.txt"), "Bennu Coffee")
    full = by_name(parse_fixture("search_state_austin.txt"), "Bennu Coffee")
    assert limited.ids == full.ids
    assert limited.address == full.address
    assert limited.website_url == full.website_url


def test_parser_implements_the_port() -> None:
    parser: PlaceParser = make_parser()
    assert parser.parse_place(raw_fixture("search_state_dhaka.txt")).raw_count == 1
