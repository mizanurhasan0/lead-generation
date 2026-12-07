# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Wrong-website guard (04-enrich.md section 5)."""

from leadatlas.domain import ListingHints
from leadatlas.enrich.crawl.mismatch import (
    GuardVerdict,
    Signal,
    fold,
    listing_matches,
    national_significant_number,
    to_ascii_digits,
)
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.unit.enrich.crawl.helpers import FakePhones
from tests.unit.enrich.fetch.helpers import fixture_text

PHONES = FakePhones()
FILLER = (
    "<p>" + "We serve fresh food and friendly service every single day of the week. " * 4 + "</p>"
)


def _verdict(html: str, hints: ListingHints, site: str = "example-cafe.com") -> GuardVerdict:
    return listing_matches(scan_html(html), site, hints, PHONES)


def test_guard_signals() -> None:
    home = fixture_text("plain/home.html")
    hints = ListingHints(name="Brightside Bakery LLC", phone_e164="+15125550142", category="Bakery")
    verdict = _verdict(home, hints, "brightsidebakery.com")
    assert verdict == GuardVerdict(False, Signal.MATCH, Signal.MATCH, Signal.MATCH)
    by_label = _verdict(
        f"<body>{FILLER}</body>", ListingHints(name="Zephyrine Ltd"), "zephyrine.com"
    )
    assert by_label.name is Signal.MATCH
    acronym = _verdict(f"<body>{FILLER}</body>", ListingHints(name="Kent Bay Wine"), "kbw.com")
    assert acronym.name is Signal.MATCH
    bengali_digits = f"<body>{FILLER}<p>ফোন: ০১৭১২-৩৪৫৬৭৮</p></body>"
    bd = ListingHints(name="Rahim Motors", phone_e164="+8801712345678")
    assert _verdict(bengali_digits, bd).phone is Signal.MATCH
    tel = f'<body>{FILLER}<a href="tel:+1-512-555-0142">call</a></body>'
    assert _verdict(tel, ListingHints(name="X", phone_e164="+15125550142")).phone is Signal.MATCH
    unknown_phone = _verdict(tel, ListingHints(name="X", phone_e164="+19995550000"))
    assert unknown_phone.phone is Signal.UNKNOWN  # cannot compute a national number
    jsonld = (
        '<script type="application/ld+json">{"name":"Quillfeather Studio","telephone":"+1 512 555 0142"}'
        f"</script><body>{FILLER}</body>"
    )
    verdict = _verdict(jsonld, ListingHints(name="Quillfeather", phone_e164="+15125550142"))
    assert (verdict.name, verdict.phone) == (Signal.MATCH, Signal.MATCH)
    category = _verdict(
        f"<body>{FILLER}<p>Dentistry for kids</p></body>",
        ListingHints(name="Q", category="Dentist"),
    )
    assert category.category is Signal.MATCH


def test_guard_fires_on_parked() -> None:
    hints = ListingHints(
        name="Lakeside Family Dentistry", phone_e164="+15125550100", category="Dentist"
    )
    verdict = _verdict(
        fixture_text("mismatch_parked/home.html"), hints, "sunrise-dental-austin.com"
    )
    assert verdict == GuardVerdict(True, Signal.FAIL, Signal.FAIL, Signal.FAIL)


def test_guard_unknown_on_script_mismatch() -> None:
    html = fixture_text("mismatch_bengali/home.html")
    hints = ListingHints(name="New Dhaka Pharmacy", category="Pharmacy")
    verdict = _verdict(html, hints, "newdhakapharma.com.bd")
    assert verdict.name is Signal.UNKNOWN
    assert verdict.category is Signal.UNKNOWN
    assert not verdict.fired
    reverse = _verdict(
        fixture_text("plain/home.html"), ListingHints(name="রহিম মোটরস", category="গাড়ি")
    )
    assert reverse.name is Signal.UNKNOWN
    cjk = f"<body>{FILLER}<p>東京ラーメン店へようこそ</p></body>" + "<p>東京ラーメン</p>" * 30
    assert _verdict(cjk, ListingHints(name="東京ラーメン")).name is Signal.MATCH


def test_guard_needs_two_fails() -> None:
    page = f"<body>{FILLER}</body>"
    name_only = _verdict(page, ListingHints(name="Quantum Plumbing"))
    assert (name_only.name, name_only.fired) == (Signal.FAIL, False)
    name_and_phone = _verdict(
        page, ListingHints(name="Quantum Plumbing", phone_e164="+15125550142")
    )
    assert name_and_phone.fired
    phone_match = _verdict(
        page + "<p>(512) 555-0142</p>",
        ListingHints(name="Quantum Plumbing", phone_e164="+15125550142", category="Plumber"),
    )
    assert not phone_match.fired
    thin = _verdict(
        "<body>Hi</body>",
        ListingHints(name="Quantum Plumbing", phone_e164="+15125550142", category="Plumber"),
    )
    assert (thin.name, thin.category, thin.fired) == (Signal.UNKNOWN, Signal.UNKNOWN, False)
    stop_words_only = _verdict(page, ListingHints(name="The Co", phone_e164="+15125550142"))
    assert stop_words_only.name is Signal.UNKNOWN
    assert not stop_words_only.fired


def test_helpers() -> None:
    assert fold("Café Über") == "cafe uber"
    assert to_ascii_digits("০১২ ٣٤") == "012 34"
    assert national_significant_number("+15125550142", PHONES) == "5125550142"
    assert national_significant_number("+8801712345678", PHONES) == "1712345678"
    assert national_significant_number("+4930123", PHONES) is None
