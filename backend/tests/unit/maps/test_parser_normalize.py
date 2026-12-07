"""Normalizers and canary validators (02 §1.3, §1.4, §2.6, §2.7)."""

import pytest

from leadatlas.domain import GeoPoint, Weekday
from leadatlas.maps.parser_hosts import is_google_or_ad_host
from leadatlas.maps.parser_normalize import (
    address_text,
    categories,
    cid_digits,
    cid_from_data_id,
    clean_text,
    count_from_text,
    geo_pair,
    phone_text,
    rating_number,
    unwrap_url,
)
from leadatlas.maps.parser_shapes import attributes, entries_with_code, hours
from leadatlas.maps.parser_types import PayloadKind, RecordCtx
from leadatlas.maps.parser_validators import (
    attributes_ok,
    hours_ok,
)

CTX = RecordCtx(business=[], root=None, kind=PayloadKind.SEARCH, name="Cafe Uno")


def test_unwrap_google_redirect() -> None:
    raw = "/url?q=https%3A%2F%2Fexample.com%2F&sa=U"
    assert unwrap_url(raw, allow_bare=False) == "https://example.com/"
    raw = "/url?q=http://www.praxiscoffee.com/&opi=79508299&sa=U&ved=X&usg=Y"
    assert unwrap_url(raw, allow_bare=False) == "http://www.praxiscoffee.com/"
    raw = "https://www.google.com/url?url=https://shop.example.org/a%20b"
    assert unwrap_url(raw, allow_bare=False) == "https://shop.example.org/a b"
    assert unwrap_url("/url?sa=U", allow_bare=False) is None


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.google.com/maps",
        "https://maps.google.co.uk/x",
        "https://google.com.bd/",
        "https://lh3.googleusercontent.com/photo.jpg",
        "https://www.gstatic.com/x.js",
        "https://ad.doubleclick.net/click",
        "https://www.googleadservices.com/pagead/aclk?x=1",
        "https://goo.gl/abc",
        "https://www.example.com/aclk?sa=l",
        "/url?q=https://www.google.com/search",
    ],
)
def test_unwrap_rejects_google_and_ad_hosts(raw: str) -> None:
    assert unwrap_url(raw, allow_bare=False) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://notgoogle.com/", "https://notgoogle.com/"),
        ("https://google.example.com/", "https://google.example.com/"),
        (
            "HTTPS://WWW.Example.COM:8443/Path?Q=1#Frag",
            "https://www.example.com:8443/Path?Q=1#Frag",
        ),
        ("  http://example.com  ", "http://example.com"),
    ],
)
def test_unwrap_keeps_public_urls(raw: str, expected: str) -> None:
    assert unwrap_url(raw, allow_bare=False) == expected


def test_unwrap_bare_domain_only_when_allowed() -> None:
    assert unwrap_url("deardiary.coffee", allow_bare=True) == "http://deardiary.coffee/"
    assert unwrap_url("example.com/menu", allow_bare=True) == "http://example.com/menu"
    assert unwrap_url("deardiary.coffee", allow_bare=False) is None


@pytest.mark.parametrize(
    "raw",
    [
        None,
        42,
        "",
        "   ",
        "ftp://example.com/",
        "https://localhost/",
        "https://user:pw@example.com/",
        "https://example.com:99999/",
        "javascript:alert(1)",
        "https://" + "a" * 2_050 + ".com/",
        "mailto:x@example.com",
    ],
)
def test_unwrap_rejects_malformed(raw: object) -> None:
    assert unwrap_url(raw, allow_bare=True) is None


def test_google_host_detection_is_label_based() -> None:
    assert is_google_or_ad_host("www.google.com")
    assert is_google_or_ad_host("google.de.")
    assert not is_google_or_ad_host("mygoogle.com")
    assert not is_google_or_ad_host("google.example.com")


def test_hours_normalized_full_week() -> None:
    raw = [
        [
            "Thursday",
            4,
            [2026, 11, 26],
            [["7\u202fAM\u20132\u202fPM", [[7], [14]]]],
            0,
            1,
            ["Thanksgiving might affect these hours", "Thanksgiving", 2],
        ],
        ["Friday", 5, [2026, 11, 27], [["7\u00a0AM\u201312\u2009PM"], ["1 PM\u20137 PM"]]],
        ["Saturday", 6, [2026, 11, 28], [["Closed"]]],
        ["Sunday", 7, [2026, 11, 29], [["Open 24 hours", [[], []]]]],
        ["Monday", 1, [2026, 11, 30], [["7 AM\u20132 PM"]]],
        ["Tuesday", 2, [2026, 12, 1], [["7 AM\u20132 PM"]]],
        ["Wednesday", 3, [2026, 12, 2], [["7 AM\u20132 PM"]]],
    ]
    result = hours(raw, CTX)
    assert result is not None
    assert len(result) == 7
    assert result[Weekday.THURSDAY] == ("7 AM\u20132 PM",)
    assert result[Weekday.FRIDAY] == ("7 AM\u201312 PM", "1 PM\u20137 PM")
    assert result[Weekday.SATURDAY] == ("Closed",)
    assert result[Weekday.SUNDAY] == ("Open 24 hours",)
    assert hours_ok(result)


def test_hours_partial_and_closed() -> None:
    result = hours([["Friday", 5, [2026, 11, 27], [["Closed"]]]], CTX)
    assert result == {Weekday.FRIDAY: ("Closed",)}
    assert hours_ok(result)


def test_hours_shape_tolerance() -> None:
    raw = [
        "not an entry",
        [1, 2, 3, "Monday", ["9 AM\u20135 PM"]],
        ["Tuesday", ["9 AM\u20135 PM"], ["10 AM\u20136 PM"]],
        ["Tuesday", ["11 AM\u20131 PM"]],
        ["Wednesday", [[1, 2]], []],
        ["Thursday", [f"{h} AM\u2013{h} PM" for h in range(1, 10)]],
    ]
    result = hours(raw, CTX)
    assert result is not None
    assert result[Weekday.TUESDAY] == ("9 AM\u20135 PM",)
    assert len(result[Weekday.THURSDAY]) == 6
    assert Weekday.MONDAY not in result
    assert result[Weekday.WEDNESDAY] == ()


def test_hours_empty_slot_list_does_not_read_holiday_note() -> None:
    raw = [
        ["Friday", 5, [2026, 1, 1], [], 0, 1, ["Holiday hours", "Holiday", 1]],
        ["Saturday", 6, [2026, 1, 2], [["9 AM\u20135 PM"]], 0, 1],
    ]
    result = hours(raw, CTX)
    assert result == {Weekday.FRIDAY: (), Weekday.SATURDAY: ("9 AM\u20135 PM",)}
    assert hours_ok(result)


@pytest.mark.parametrize("raw", [None, "Monday", [], [["Funday", ["9 AM"]]], [[]] * 15])
def test_hours_rejects_bad_shapes(raw: object) -> None:
    assert hours(raw, CTX) is None


def test_hours_rejects_prose() -> None:
    result = hours([["Monday", ["Great coffee and friendly staff"]]], CTX)
    assert result is not None
    assert not hours_ok(result)
    assert not hours_ok({Weekday.MONDAY: ("9" + "x" * 40,)})
    assert not hours_ok({})


def test_attributes_normalizer() -> None:
    norm = attributes(group_name=(1,), group_options=(2,), option_name=(1,), option_flag=(2, 0))
    raw = [
        [
            "accessibility",
            "Accessibility",
            [
                ["/a", "Wheelchair-accessible entrance", [1]],
                ["/b", "Wheelchair-accessible toilet", [0]],
                ["/c", "Flag is a bool", [True]],
                ["/a", "Wheelchair-accessible entrance", [1]],
            ],
        ],
        ["payments", "Payments", [["/d", "Cash only", [0]]]],
        ["bad"],
        ["x", "Accessibility", [["/e", "Duplicate group", [1]]]],
    ]
    assert norm(raw, CTX) == {"Accessibility": ("Wheelchair-accessible entrance",)}
    assert norm("nope", CTX) is None
    assert norm([], CTX) == {}
    many = [["k", f"G{i}", [["/o", "Opt", [1]]]] for i in range(50)]
    result = norm(many, CTX)
    assert result is not None
    assert len(result) == 40
    assert attributes_ok(result)


def test_text_normalizer() -> None:
    assert clean_text("  Cafe\u00a0 Uno \n", 20) == "Cafe Uno"
    assert clean_text("x" * 21, 20) is None
    assert clean_text("x" * 50, 20, truncate=True) == "x" * 20
    assert clean_text("   ", 20) is None
    assert clean_text(5, 20) is None
    assert clean_text("e\u0301", 5) == "é"


def test_address_normalizer() -> None:
    norm = address_text(500, max_lines=2)
    assert norm("Cafe Uno, 1 Main St", CTX) == "1 Main St"
    assert norm("Cafe Uno", CTX) is None
    assert norm(["1 Main St", "Austin, TX", "US"], CTX) == "1 Main St, Austin, TX"
    assert norm(["1 Main St", 5], CTX) is None
    no_name = RecordCtx(business=[], root=None, kind=PayloadKind.SEARCH, name=None)
    assert norm("Cafe Uno, 1 Main St", no_name) == "Cafe Uno, 1 Main St"


def test_small_normalizers() -> None:
    assert phone_text(40)("tel:+15124896757", CTX) == "+15124896757"
    assert phone_text(40)("tel:", CTX) is None
    assert rating_number(4.75, CTX) == 4.8
    assert rating_number(True, CTX) is None
    assert rating_number(float("nan"), CTX) is None
    assert count_from_text("no digits", CTX) is None
    assert count_from_text("1" * 41, CTX) is None
    assert cid_digits(123, CTX) == "123"
    assert cid_digits(0, CTX) is None
    assert cid_digits(" 456 ", CTX) == "456"
    assert cid_digits("١٢", CTX) is None
    assert cid_digits(True, CTX) is None
    assert categories(100, 3)(["A", "B", "A", "C", "D"], CTX) == ("A", "B", "C")
    assert categories(100, 3)(["A", 5], CTX) is None
    assert categories(100, 3)([], CTX) is None
    assert categories(100, 3)("A", CTX) is None
    point = geo_pair((2,), (3,))
    assert point([None, None, 23.8, 90.4], CTX) == GeoPoint(lat=23.8, lng=90.4)
    assert point([None, None, 91.0, 90.4], CTX) is None
    assert point([None, None, "23.8", 90.4], CTX) is None


def test_cid_derivation() -> None:
    assert cid_from_data_id({"ids.data_id": "0x8644b5b055cd46fd:0x90bd2653f9c3ab4d"}) == (
        "10429534454174427981"
    )
    assert cid_from_data_id({}) is None
    assert cid_from_data_id({"ids.data_id": "0x1"}) is None
    assert cid_from_data_id({"ids.data_id": "0x1:zz"}) is None
    assert cid_from_data_id({"ids.data_id": "0x1:0xzz"}) is None
    assert cid_from_data_id({"ids.data_id": "0x1:0x0"}) is None


def test_day_without_slot_list_is_unknown() -> None:
    raw = [["Monday", 1, [2026, 1, 1], ["Holiday", "Holiday", 1]], ["Tuesday", ["  "]]]
    assert hours(raw, CTX) == {Weekday.TUESDAY: ()}


def test_entries_with_code_selector() -> None:
    select = entries_with_code(code=(0,), value=4)
    assert select("nope") is None
    assert select([[3, "x"], [True, "y"]]) is None
    assert select([[4, "a"], [3, "b"], [4, "c"]]) == [[4, "a"], [4, "c"]]
