"""Phone extraction: sources, pre-filters, acceptance and regions (04-enrich.md section 6.2)."""

import pytest

from leadatlas.domain import PageKind
from leadatlas.enrich.extract import extract_phones, phone_regions
from leadatlas.enrich.extract.phone_text import ascii_digits, is_labelled, prefilter
from leadatlas.enrich.extract.phones import cctld_region, parse_valid
from leadatlas.enrich.extract.types import PhoneSource
from tests.unit.enrich.extract.helpers import page


def _numbers(body: str, regions: tuple[str, ...] = ("DE",), **kwargs: object) -> set[str]:
    doc = page(body, **kwargs)  # type: ignore[arg-type]
    return {c.e164 for c in extract_phones(doc, regions=regions)}


@pytest.mark.parametrize(
    "text",
    [
        "Stand: 12.03.2024",
        "Datum 2024-03-12",
        "Öffnungszeiten 09:00 - 18:00 Uhr",
        "Since 1998 - 2024",
        "Lage 52.520008, 13.404954",
        "Server 192.168.100.200",
        "Preis 3012345678 €",
        "Price € 030123456",
        "Price ৳ 01712345678",
        "Tk 01712345678",
        "USt-IdNr.: DE 301234567",
        "HRB 30123456 B",
        "Steuernummer 30/123/45678",
        "IBAN DE89 3704 0044 0532 0130 00",
        "Fax: 030 12345678",
        "Telefax +49 30 1234567",
        "PLZ 10115",
        "Postfach 3012345",
        "Trade License 01712345678",
        "VAT No 0301234567",
    ],
)
def test_phone_false_positives(text: str) -> None:
    assert _numbers(f"<p>{text}</p>", regions=("DE", "BD")) == set()


def test_prefilter_keeps_offsets_and_real_numbers() -> None:
    text = "Fax: 030 1234567, Tel: 030 7654321"
    filtered = prefilter(text)
    assert len(filtered) == len(text)
    assert "1234567" not in filtered
    assert "030 7654321" in filtered


def test_ascii_digits() -> None:
    assert ascii_digits("০১৭১২") == "01712"
    assert ascii_digits("abc") == "abc"


def test_is_labelled() -> None:
    text = "Telefon: 030 1234567 and much later in a long sentence: 030 7654321"
    assert is_labelled(text, text.index("030"))
    assert not is_labelled(text, text.rindex("030"))
    assert is_labelled("📞 01712345678", 2)


def test_phone_sources_and_acceptance() -> None:
    head = (
        '<script type="application/ld+json">{"@type": "LocalBusiness",'
        ' "telephone": "+49 30 2345678", "faxNumber": "+49 30 9999999"}</script>'
    )
    body = (
        '<a href="tel:+49%2030%201234567;ext=12">Call</a>'
        '<a href="callto:030-3456789">Call</a>'
        '<a href="https://wa.me/4915112345678">WA</a>'
        '<span itemprop="telephone">030 4567890</span>'
        "<p>Mobil: +49 151 23456789</p>"
    )
    found = {c.e164: c.source for c in extract_phones(page(body, head=head), regions=("DE",))}
    assert found["+49301234567"] is PhoneSource.TEL_HREF
    assert found["+49303456789"] is PhoneSource.TEL_HREF
    assert found["+4915112345678"] is PhoneSource.WHATSAPP
    assert found["+49302345678"] is PhoneSource.JSONLD
    assert found["+4915123456789"] is PhoneSource.TEXT
    assert "+49309999999" not in found
    assert PhoneSource.JSONLD in {
        c.source for c in extract_phones(page(body), regions=("DE",)) if c.e164 == "+49304567890"
    }


def test_invalid_href_numbers_dropped() -> None:
    assert _numbers('<a href="tel:12345">x</a><a href="tel:+49 30 1">y</a>') == set()


def test_national_form_is_marked_and_labelled() -> None:
    body = "<p>Telefon: 030 1234567</p><p>Unsere Filiale in der Altstadt 030 7654321</p>"
    body += "<p>+49 30 2345678</p>"
    found = {c.e164: c for c in extract_phones(page(body), regions=("DE",))}
    assert not found["+49301234567"].international
    assert found["+49301234567"].evidence.labelled
    assert not found["+49307654321"].evidence.labelled
    assert found["+49302345678"].international


def test_no_region_finds_only_international() -> None:
    assert _numbers("<p>030 1234567 or +49 30 2345678</p>", regions=()) == {"+49302345678"}


def test_phone_region_order() -> None:
    # 01712345678 is valid in DE and BD; the first region wins.
    body = "<p>Phone 01712345678</p>"
    (de,) = extract_phones(page(body), regions=("DE", "BD"))
    (bd,) = extract_phones(page(body), regions=("BD", "DE"))
    assert (de.e164, de.region) == ("+491712345678", "DE")
    assert (bd.e164, bd.region) == ("+8801712345678", "BD")


def test_phone_regions_hints_before_cctld() -> None:
    assert phone_regions("BD", "rahim.de") == ("BD", "DE")
    assert phone_regions(None, "rahim.com.bd") == ("BD",)
    assert phone_regions("GB", "rahim.co.uk") == ("GB",)
    assert phone_regions(None, "rahim.com") == ()
    assert phone_regions(None, "rahim.io") == ()
    assert phone_regions("de", None) == ("DE",)
    assert cctld_region("rahim.uk") == "GB"
    assert cctld_region("") is None


def test_phone_folding() -> None:
    body = '<a href="tel:+493012345678">x</a><p>Tel. 030 12345678</p><p>Tel. +49 (0)30 12345678</p>'
    candidates = extract_phones(page(body), regions=("DE",))
    assert {c.e164 for c in candidates} == {"+493012345678"}


def test_bengali_digits_and_bd_forms() -> None:
    body = "<p>ফোন: ০১৭১২৩৪৫৬৭৮</p><p>Hotline +880 1812-345678</p><p>Price ৳ 1500</p>"
    assert _numbers(body, regions=("BD",)) == {"+8801712345678", "+8801812345678"}


def test_phone_list_page_cap() -> None:
    rows = "".join(f"<tr><td>Branch {i}</td><td>030 {1234500 + i}</td></tr>" for i in range(30))
    body = f'<table>{rows}</table><p>Telefon: 030 7654321</p><a href="tel:+49302345678">x</a>'
    found = _numbers(body, kind=PageKind.OTHER)
    assert found == {"+49307654321", "+49302345678"}


def test_candidate_cap_and_credit_flag() -> None:
    body = "<footer>Website by Pixel, call +49 30 1234567</footer>"
    (candidate,) = extract_phones(page(body), regions=())
    assert candidate.evidence.in_credit
    assert candidate.evidence.in_footer


def test_parse_valid() -> None:
    number = parse_valid("030 1234567", ("DE",))
    assert number is not None
    assert parse_valid("x" * 100, ()) is None
    assert parse_valid("", ()) is None
    assert parse_valid("12", ("DE",)) is None
