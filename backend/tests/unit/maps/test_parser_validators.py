"""Canary validators (02 §1.3)."""

import pytest

from leadatlas.domain import GeoPoint
from leadatlas.maps.parser_hosts import host_ok, is_google_or_ad_host
from leadatlas.maps.parser_normalize import (
    trimmed_url,
    unwrap_url,
)
from leadatlas.maps.parser_types import PayloadKind, RecordCtx
from leadatlas.maps.parser_validators import (
    cid_ok,
    country_ok,
    data_id_ok,
    has_letter,
    https_url,
    is_number,
    location_ok,
    phone_like,
    place_id_ok,
    plus_code_ok,
    postal_ok,
    public_http_url,
    rating_ok,
    review_count_ok,
    split_http_url,
    text_ok,
    tz_ok,
)

CTX = RecordCtx(business=[], root=None, kind=PayloadKind.SEARCH, name="Cafe Uno")


@pytest.mark.parametrize(
    ("check", "good", "bad"),
    [
        (rating_ok, [0, 0.0, 5, 5.0, 4.8], [-0.1, 5.1, True, float("nan"), float("inf")]),
        (review_count_ok, [0, 1, 50_000_000], [-1, 50_000_001, True, 1.0]),
        (country_ok, ["US", "BD"], ["us", "USA", "U", "U1"]),
        (
            cid_ok,
            ["1", "18446744073709551615"],
            ["0", "012", "18446744073709551616", "1" * 21, "x"],
        ),
        (
            data_id_ok,
            ["0x8644b5b055cd46fd:0x90bd2653f9c3ab4d", "0X1:0XA", "0x1:0xe9b8bf27f1250d2"],
            ["0x:0x1", "0x" + "1" * 17 + ":0x1", "8644:90bd", "0x1:0x1:0x1"],
        ),
        (
            place_id_ok,
            ["ChIJ_UbNVbC1RIYRTavD-VMmvZA", "ChIJ" + "a" * 10],
            ["ChIJ" + "a" * 9, "GhIJabcdefghijk", "ChIJ" + "a" * 251, "ChIJ abc defghij"],
        ),
        (postal_ok, ["78702", "1212", "SW1A 1AA", "12"], ["1", "1" * 13, "-1234", "12 "]),
        (
            phone_like,
            ["+1 512-489-6757", "01343-831878", "12345", "555 1234 ext 12"],
            ["1234", "1" * 21, "call us maybe 12345", "x" * 41],
        ),
        (
            plus_code_ok,
            ["QCMJ+3HJ", "QCMJ+3H Dhaka", "8FVC9G8F+6X"],
            ["QCMJ", "ABCD+12", "QCMJ+3HJ" + " x" * 50],
        ),
        (
            tz_ok,
            ["UTC", "America/Chicago", "Asia/Dhaka", "America/Argentina/Buenos_Aires", "Etc/GMT+5"],
            ["Chicago", "America/", "A/B/C/D", "x" * 65],
        ),
        (has_letter, ["Open", "Ñ"], ["12:30", "·", ""]),
        (public_http_url, ["https://example.com/"], ["https://www.google.com/", "example.com"]),
        (https_url, ["https://lh3.googleusercontent.com/p"], ["http://example.com/", "nope"]),
    ],
)
def test_canary_ranges(check: object, good: list[object], bad: list[object]) -> None:
    assert callable(check)
    for value in good:
        assert check(value), value
    for value in bad:
        assert not check(value), value


def test_location_validator() -> None:
    assert location_ok(GeoPoint(lat=30.27, lng=-97.72))
    assert location_ok(GeoPoint(lat=0.0, lng=1.0))
    assert not location_ok(GeoPoint(lat=0.0, lng=0.0))


def test_text_validator() -> None:
    assert text_ok("Cafe", 10)
    assert not text_ok(" ", 10)
    assert not text_ok("x" * 11, 10)
    assert not text_ok("a\x07b", 10)


def test_url_length_caps() -> None:
    long_url = "https://example.com/" + "a" * 2_048
    assert trimmed_url(long_url, CTX) is None
    assert trimmed_url("  https://example.com/x ", CTX) == "https://example.com/x"
    assert trimmed_url(" ", CTX) is None
    assert not public_http_url(long_url)
    assert not https_url(long_url)


def test_huge_ints_are_not_numbers() -> None:
    assert not is_number(10**400)
    assert not is_number(-(10**400))
    assert is_number(2**53)
    assert not rating_ok(10**400)


@pytest.mark.parametrize(
    "url",
    [
        "https://exa mple.com/",
        "https://exa_mple.com/",
        "https://-example.com/",
        "https://example-.com/",
        "https://" + "a" * 64 + ".com/",
        "https://example..com/",
        "https://ex%41mple.com/",
    ],
)
def test_split_http_url_rejects_bad_host_characters(url: str) -> None:
    assert split_http_url(url) is None
    assert not public_http_url(url)
    assert unwrap_url(url, allow_bare=False) is None


def test_split_http_url_accepts_ldh_and_idna_hosts() -> None:
    assert split_http_url("https://my-cafe.example.co.uk/menu") is not None
    assert split_http_url("https://café.example/") is not None
    assert split_http_url("https://xn--caf-dma.example/") is not None


@pytest.mark.parametrize(
    "host",
    [
        "google.com",
        "www.google.com",
        "maps.google.co.uk",
        "google.com.bd",
        "google.de",
        "news.google.co.jp",
        "GOOGLE.COM.",
    ],
)
def test_google_registrable_domains_rejected(host: str) -> None:
    assert is_google_or_ad_host(host)
    assert unwrap_url(f"https://{host}/x", allow_bare=False) is None


@pytest.mark.parametrize(
    "host",
    [
        "google.abc.io",
        "google.example.com",
        "notgoogle.com",
        "google.cafe.de",
        "googleit.com",
        "google.io.example",
    ],
)
def test_non_google_hosts_kept(host: str) -> None:
    assert not is_google_or_ad_host(host)
    assert unwrap_url(f"https://{host}/", allow_bare=False) == f"https://{host}/"


def test_host_ok_limits() -> None:
    assert not host_ok("")
    assert not host_ok(".".join(["a" * 60] * 5))
    assert not host_ok("localhost")
    assert host_ok("example.com")
