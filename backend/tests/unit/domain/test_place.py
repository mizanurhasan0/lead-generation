import pytest
from pydantic import ValidationError

from leadatlas.domain import Address, Place, PlaceIds, Weekday
from leadatlas.domain.base import FrozenMap
from tests.fakes.factories import make_place


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        ({"place_id": "ChIJ1", "cid": "42", "data_id": "0x1:0x2"}, "pid:ChIJ1"),
        ({"place_id": None, "cid": "42", "data_id": "0x1:0x2"}, "cid:42"),
        ({"place_id": None, "cid": None, "data_id": "0x1:0x2"}, "did:0x1:0x2"),
        ({"place_id": None, "cid": None, "data_id": None}, None),
    ],
)
def test_dedup_key_precedence(ids: dict[str, str | None], expected: str | None) -> None:
    assert PlaceIds.model_validate(ids).dedup_key() == expected


def test_place_ids_default_unknown_and_non_empty() -> None:
    assert PlaceIds.model_validate({"place_id": "x"}) == PlaceIds(place_id="x")
    assert PlaceIds().dedup_key() is None
    with pytest.raises(ValidationError):
        PlaceIds(place_id="", cid=None, data_id=None)


def test_address_defaults_to_all_unknown() -> None:
    assert Address().model_dump() == dict.fromkeys(
        ("full", "street", "city", "postal_code", "region", "country_code")
    )


@pytest.mark.parametrize("rating", [0.0, 2.5, 5.0, None])
def test_rating_accepts_0_to_5(rating: float | None) -> None:
    assert make_place(rating=rating).rating == rating


@pytest.mark.parametrize("rating", [-0.1, 5.1, float("inf")])
def test_rating_rejects_outside_0_to_5(rating: float) -> None:
    with pytest.raises(ValidationError):
        make_place(rating=rating)


def test_review_count_non_negative() -> None:
    assert make_place(review_count=0).review_count == 0
    with pytest.raises(ValidationError):
        make_place(review_count=-1)


def test_name_required_non_empty() -> None:
    with pytest.raises(ValidationError):
        make_place(name="")


def test_fetched_at_must_be_timezone_aware() -> None:
    with pytest.raises(ValidationError):
        make_place(fetched_at="2026-01-01T00:00:00")


def test_mappings_are_immutable() -> None:
    hours = {"monday": ["09:00-17:00"]}
    place = make_place(hours=hours, attributes={"Service options": ["Dine-in"]})
    assert place.hours is not None
    assert isinstance(place.hours, FrozenMap)
    assert place.hours[Weekday.MONDAY] == ("09:00-17:00",)
    assert isinstance(place.attributes, FrozenMap)
    assert isinstance(make_place().attributes, FrozenMap)
    with pytest.raises(TypeError):
        place.hours[Weekday.TUESDAY] = ()  # type: ignore[index]  # mutation must fail


def test_categories_are_tuples() -> None:
    place = make_place(categories=["Dentist", "Clinic"])
    assert place.categories == ("Dentist", "Clinic")


def test_place_json_round_trip() -> None:
    place = make_place(
        ids={"place_id": "ChIJ1", "cid": "123", "data_id": None},
        rating=4.5,
        review_count=10,
        hours={"monday": ["9-5"], "sunday": []},
        attributes={"Accessibility": ["Wheelchair"]},
        address={"city": "Dhaka", "country_code": "BD"},
        location={"lat": 23.8, "lng": 90.4},
        categories=["Dentist"],
    )
    restored = Place.model_validate_json(place.model_dump_json())
    assert restored == place
    assert hash(restored) == hash(place)
