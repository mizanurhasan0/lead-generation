# ruff: noqa: E501 - the policy table reads best as one case per line
"""Merge policy table of 05-storage.md section 4, row folding, never-nulls property."""

import uuid
from dataclasses import fields, replace
from datetime import timedelta
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from leadatlas.storage.merge import created_fields, fold_rows, merge_business
from leadatlas.storage.records import BusinessRecord
from tests.fakes.clock import DEFAULT_START

T0 = DEFAULT_START
NOW = T0 + timedelta(days=1)
PHONE_A: dict[str, Any] = {
    "phone_raw": "017 1",
    "phone_e164": "+8801712345678",
    "phone_national": "01712-345678",
    "phone_region": "BD",
    "phone_line_type": "mobile",
    "phone_valid": True,
}
PHONE_B = {**PHONE_A, "phone_raw": "018", "phone_e164": "+8801812345678"}
SITE_A = {
    "website_url": "https://a.example/",
    "website_kind": "site",
    "website_domain": "a.example",
}


def rec(at: int = 0, **values: Any) -> BusinessRecord:
    """A record seen ``at`` seconds after T0."""
    seen = T0 + timedelta(seconds=at)
    base: dict[str, object] = {
        "name": "Acme",
        "place_id": "P",
        "last_source": "fast_search",
        "first_seen_at": seen,
        "last_seen_at": seen,
        "updated_at": seen,
    }
    return BusinessRecord(**{**base, **values})


# (old values, new values, expected stored subset, expected changed_fields); new is fresher.
CASES: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any], set[str]]] = [
    ({"name": "A"}, {"name": "B"}, {"name": "B"}, {"name"}),
    ({"primary_category": "Cafe"}, {"primary_category": None}, {"primary_category": "Cafe"}, set()),
    ({"categories": ("a", "b")}, {"categories": ("c", "a")}, {"categories": ("a", "b", "c")}, {"categories"}),
    ({"city": "Dhaka", "address_full": "x"}, {"address_full": "y"}, {"city": "Dhaka", "address_full": "y"}, {"address"}),
    ({"lat": 1.0, "lng": 2.0}, {"lat": 1.0000005, "lng": 2.0}, {"lat": 1.0}, set()),
    ({"lat": 1.0, "lng": 2.0}, {"lat": 1.1, "lng": 2.0}, {"lat": 1.1}, {"location"}),
    (PHONE_A, PHONE_B, PHONE_B, {"phone_raw", "phone"}),
    (PHONE_A, {**PHONE_A, "phone_raw": "x"}, PHONE_A, set()),
    ({"phone_raw": "1"}, {"phone_raw": "2"}, {"phone_raw": "2"}, {"phone_raw"}),
    (PHONE_A, {"phone_raw": "2"}, PHONE_A, set()),
    (SITE_A, {"website_kind": "none"}, SITE_A, set()),
    (SITE_A, {**SITE_A, "website_url": "https://www.a.example/x"}, SITE_A, set()),
    (SITE_A, {"website_url": "bad", "website_kind": "invalid"}, SITE_A, set()),
    ({}, {"website_url": "bad", "website_kind": "invalid"}, {"website_kind": "invalid"}, {"website_url", "website_kind"}),
    (SITE_A, {"website_url": "https://fb.com/a", "website_kind": "social_only"},
     {"website_kind": "social_only", "website_domain": None}, {"website_url", "website_kind"}),
    ({"rating": 4.5, "review_count": 10}, {"rating": 0.0, "review_count": 0}, {"rating": 0.0, "review_count": 0}, {"rating", "review_count"}),
    ({"rating": 4.5, "review_count": 10}, {"rating": None, "review_count": None}, {"rating": 4.5, "review_count": 10}, set()),
    ({"price_level": "$"}, {"price_level": "$$"}, {"price_level": "$$"}, {"price_level"}),
    ({"hours": {"monday": ("9-5",)}}, {"hours": {"tuesday": ("1-2",)}}, {"hours": {"tuesday": ("1-2",)}}, {"hours"}),
    ({"hours": {"monday": ("9-5",)}}, {"hours": None}, {"hours": {"monday": ("9-5",)}}, set()),
    ({"plus_code": "A"}, {"plus_code": "B"}, {"plus_code": "A"}, set()),
    ({"maps_url": None}, {"maps_url": "u"}, {"maps_url": "u"}, {"maps_url"}),
    ({"attributes": {"g": ("a",)}}, {"attributes": {"g": ("b",), "h": ("c",)}},
     {"attributes": {"g": ("a", "b"), "h": ("c",)}}, {"attributes"}),
    ({"cid": "1"}, {"cid": "2"}, {"cid": "2", "prior_ids": ("cid:1",)}, {"ids"}),
    ({"cid": "2", "prior_ids": ("cid:1",)}, {"cid": "1"}, {"cid": "2"}, set()),
]  # fmt: skip


@pytest.mark.parametrize(("old", "new", "expected", "changed"), CASES)
def test_merge_policy_table(
    old: dict[str, Any], new: dict[str, Any], expected: dict[str, Any], changed: set[str]
) -> None:
    merged, names = merge_business(rec(**old), rec(at=10, **new), NOW)
    for name, value in expected.items():
        assert getattr(merged, name) == value, name
    assert names == changed
    assert merged.seen_count == 2
    assert merged.last_seen_at == T0 + timedelta(seconds=10)
    assert merged.updated_at == (NOW if changed else T0)


def test_merge_stale_observation_fills_only() -> None:
    old = rec(at=100, name="New", rating=4.0, last_source="detail_rpc")
    merged, names = merge_business(
        old, rec(at=50, name="Old", rating=1.0, timezone="Asia/Dhaka"), NOW
    )
    assert (merged.name, merged.rating, merged.timezone) == ("New", 4.0, "Asia/Dhaka")
    assert merged.last_source == "detail_rpc"
    assert merged.first_seen_at == T0 + timedelta(seconds=50)
    assert names == {"timezone"}


def test_fingerprint_recomputed_only_with_ids() -> None:
    located: dict[str, Any] = {"address_full": "1 Main", "lat": 1.0, "lng": 2.0}
    merged, _ = merge_business(rec(**located), rec(at=1, name="Renamed"), NOW)
    assert merged.fingerprint is not None
    idless = rec(place_id=None, fingerprint="1:fixed", **located)
    merged, _ = merge_business(idless, rec(at=1, place_id=None, name="Other"), NOW)
    assert merged.fingerprint == "1:fixed"


def test_fold_rows() -> None:
    survivor = rec(place_id=None, cid="1", rating=4.0, id=uuid.uuid4(), seen_count=2)
    other = rec(
        at=-5, place_id="P", cid="9", prior_ids=("did:x",), rating=1.0, review_count=3, seen_count=4,
        categories=("a",),
    )  # fmt: skip
    folded = fold_rows(survivor, (other,))
    assert (folded.place_id, folded.cid) == ("P", "1")
    assert set(folded.prior_ids) == {"cid:9", "did:x"}
    assert (folded.rating, folded.review_count) == (4.0, 3)
    assert folded.seen_count == 6
    assert folded.first_seen_at == T0 - timedelta(seconds=5)
    assert folded.categories == ("a",)


def test_created_fields() -> None:
    names = created_fields(rec(rating=0.0, hours={}, website_kind="none", **PHONE_A))
    assert names == {"ids", "name", "rating", "phone_raw", "phone"}


_text = st.none() | st.text(min_size=1, max_size=5)
_values = st.fixed_dictionaries(
    {},
    optional={
        "primary_category": _text,
        "city": _text,
        "rating": st.none() | st.floats(0, 5),
        "review_count": st.none() | st.integers(0, 50),
        "price_level": _text,
        "plus_code": _text,
        "phone_raw": _text,
        "lat": st.none() | st.floats(-1, 1),
        "hours": st.none() | st.just({"monday": ("9-5",)}),
        "cid": _text,
    },
)


@settings(max_examples=200, deadline=None)
@given(old=_values, new=_values, delta=st.integers(-100, 100))
def test_merge_never_nulls(old: dict[str, Any], new: dict[str, Any], delta: int) -> None:
    for values in (old, new):
        values["lng"] = None if values.get("lat") is None else 0.5
    before = rec(at=0, **old)
    merged, _ = merge_business(before, rec(at=delta, **new), NOW)
    for f in fields(BusinessRecord):
        if getattr(before, f.name) is not None and f.name not in {"website_domain"}:
            assert getattr(merged, f.name) is not None, f.name
    assert merged.first_seen_at <= before.first_seen_at
    assert replace(merged, updated_at=before.updated_at).seen_count == 2
