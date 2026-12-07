"""Layout drift: moved slots, moved containers, damaged records (02 §1.2, §2.3 to §2.5, §2.8).

Drift payloads are built in memory from the captured fixtures (02 §11).
"""

import json

import pytest

from leadatlas.domain import Place
from tests.unit.maps.test_parser_support import (
    encode,
    first_business,
    get_path,
    make_parser,
    parse_fixture,
    records_of,
    root_of,
    set_path,
    single_record_payload,
)

AUSTIN = "search_state_austin.txt"


def parse_one(business: list[object]) -> tuple[Place, dict[str, int], tuple[str, ...]]:
    result = make_parser().parse_search(single_record_payload(business))
    assert len(result.places) == 1
    return result.places[0], dict(result.fallback_hits), result.warnings


def field_value(place: object, field: str) -> object:
    value = place
    for part in field.split("."):
        value = getattr(value, part)
    return value


@pytest.mark.parametrize(
    ("field", "primary", "expected"),
    [
        ("ids.place_id", (78,), "ChIJ_UbNVbC1RIYRTavD-VMmvZA"),
        ("address.full", (39,), "1212 Chicon St #103, Austin, TX 78702, United States"),
        ("address.street", (183, 1, 1), "1212 Chicon St #103"),
        ("address.city", (183, 1, 3), "Austin"),
        ("address.country_code", (183, 1, 6), "US"),
        ("phone_raw", (178, 0, 0), "+15124896757"),
        ("website_url", (7, 0), "http://deardiary.coffee/"),
        ("review_count", (4, 8), 683),
        ("status_text", (203, 1, 4, 0), "Closed"),
    ],
)
def test_moved_slot_falls_back_and_counts(
    field: str, primary: tuple[int, ...], expected: object
) -> None:
    business = first_business()
    set_path(business, primary, None)
    place, hits, _ = parse_one(business)
    assert field_value(place, field) == expected
    assert hits == {field: 1}


def test_address_lines_are_the_last_fallback() -> None:
    business = first_business()
    set_path(business, (39,), None)
    set_path(business, (18,), None)
    place, hits, _ = parse_one(business)
    assert field_value(place, "address.full") == "1212 Chicon St #103, Austin, TX 78702"
    assert hits == {"address.full": 1}


def test_secondary_record_detection_and_data_id_fallback() -> None:
    business = first_business()
    set_path(business, (10,), None)
    place, hits, _ = parse_one(business)
    assert field_value(place, "ids.data_id") == "0x8644b5b055cd46fd:0x90bd2653f9c3ab4d"
    assert hits == {"ids.data_id": 1, "_record": 1}


def test_secondary_record_detection_without_any_data_id() -> None:
    business = first_business()
    set_path(business, (10,), None)
    set_path(business, (227,), None)
    place, hits, _ = parse_one(business)
    assert field_value(place, "ids.data_id") is None
    assert field_value(place, "ids.cid") is None
    assert field_value(place, "ids.place_id") == "ChIJ_UbNVbC1RIYRTavD-VMmvZA"
    assert hits == {"_record": 1}


def test_validator_rejection_falls_through_in_payload() -> None:
    business = first_business()
    set_path(business, (183, 1, 6), "United States")
    place, hits, warnings = parse_one(business)
    assert field_value(place, "address.country_code") == "US"
    assert hits == {"address.country_code": 1}
    assert not any(w.startswith("canary") for w in warnings)


def test_all_candidates_invalid_emits_canary() -> None:
    business = first_business()
    set_path(business, (4, 7), 7.3)
    place, hits, warnings = parse_one(business)
    assert field_value(place, "rating") is None
    assert "canary:rating:1" in warnings
    assert hits == {}


def test_zero_review_count_preserved() -> None:
    business = first_business()
    set_path(business, (4, 8), 0)
    place, hits, _ = parse_one(business)
    assert field_value(place, "review_count") == 0
    assert hits == {}


@pytest.mark.parametrize("display", ["1.234", "1,234", "1,234 reviews"])
def test_review_count_text_fallback(display: str) -> None:
    business = first_business()
    set_path(business, (4, 8), None)
    set_path(business, (4, 3, 1), display)
    place, hits, _ = parse_one(business)
    assert field_value(place, "review_count") == 1234
    assert hits == {"review_count": 1}


def test_bool_is_not_a_number() -> None:
    business = first_business()
    set_path(business, (4, 7), True)
    set_path(business, (4, 8), True)
    set_path(business, (4, 3, 1), None)
    place, _, warnings = parse_one(business)
    assert field_value(place, "rating") is None
    assert field_value(place, "review_count") is None
    assert {"canary:rating:1", "canary:review_count:1"} <= set(warnings)


def test_reservation_scan_fallback() -> None:
    business = first_business("search_state_dhaka.txt")
    set_path(business, (46,), [[None, "facebook.com"], [["https://book.example.org/t"]]])
    place, hits, _ = parse_one(business)
    assert field_value(place, "reservation_url") == "https://book.example.org/t"
    assert hits == {"reservation_url": 1}


def test_hours_prose_rejected_with_canary() -> None:
    business = first_business()
    set_path(business, (203, 0), [["Monday", 1, ["Lovely staff, would visit again"]]])
    place, _, warnings = parse_one(business)
    assert field_value(place, "hours") is None
    assert "canary:hours:1" in warnings


def test_cid_mismatch_yields_none() -> None:
    business = first_business()
    root: list[object] = [None] * 26
    root[6] = business
    root[25] = [None, None, None, [[None] * 13 + [[[[None, "123"]]]]]]
    result = make_parser().parse_place(encode(root))
    assert result.places[0].ids.cid is None
    assert "canary:ids.cid_mismatch:1" in result.warnings
    set_path(root, (25, 3, 0, 13, 0, 0, 1), "10429534454174427981")
    agreed = make_parser().parse_place(encode(root))
    assert agreed.places[0].ids.cid == "10429534454174427981"
    assert agreed.warnings == ()


def test_owner_and_review_slots_are_never_parsed() -> None:
    business = first_business()
    marker = "OWNERSECRET"
    for slot in (57, 157, 142, 175):
        set_path(business, (slot,), [marker, f"https://{marker.lower()}.example.com/", "+1 555"])
    place, _, warnings = parse_one(business)
    assert marker.lower() not in json.dumps(place.model_dump(mode="json")).lower()
    assert not any(marker in w for w in warnings)


def test_warnings_contain_no_scraped_text() -> None:
    root = root_of(AUSTIN)
    business = records_of(root)[0]
    set_path(business, (4, 7), 9.9)
    set_path(business, (203, 0), [["Monday", 1, ["Dear Diary prose"]]])
    result = make_parser().parse_search(encode(root))
    names = [p.name for p in parse_fixture(AUSTIN).places]
    for warning in result.warnings:
        assert all(name not in warning for name in names)
        assert "Dear Diary" not in warning
    assert get_path(business, (11,)) == "Dear Diary Coffee"


def test_huge_int_rating_is_a_canary_not_a_rule_error() -> None:
    business = first_business()
    set_path(business, (4, 7), 10**400)
    place, hits, warnings = parse_one(business)
    assert field_value(place, "rating") is None
    assert "canary:rating:1" in warnings
    assert not any(w.startswith("rule_error") for w in warnings)
    assert hits == {}
