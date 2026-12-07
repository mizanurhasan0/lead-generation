"""Property tests: extractors never raise and stay fast on arbitrary or pathological input."""

import time

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from leadatlas.domain import PageDoc, PageKind
from leadatlas.enrich.extract import (
    emails_from_parsed,
    extract_emails,
    extract_phones,
    extract_socials,
    parse_page,
    parse_social_url,
    phones_from_parsed,
    socials_from_parsed,
    validate_email,
)
from leadatlas.enrich.extract.email_filters import repair_email
from leadatlas.enrich.tech import detect_tech

FRAGMENTS = st.sampled_from(
    [
        "<a href='mailto:",
        "<a href='tel:",
        "<a href='https://facebook.com/",
        "@",
        ".",
        " at ",
        " dot ",
        "[at]",
        "info",
        "rahim.com",
        "+49 30 1234567",
        "০১৭১২৩৪৫৬৭৮",
        "<footer>",
        "</footer>",
        "<span>",
        "</span>",
        "<div hidden>",
        "<script type='application/ld+json'>",
        '{"email": "a@b.com"}',
        "</script>",
        "'>",
        '"',
        "<!--",
        "-->",
        "https://wa.me/",
        "data-cfemail='",
        "zz",
        "Fax",
        "Tel:",
        "€",
        "12.03.2024",
        "\\/",
        "<br>",
        "\n",
    ]
)
HTML = st.one_of(st.text(max_size=400), st.lists(FRAGMENTS, max_size=80).map("".join))


def _doc(html: str) -> PageDoc:
    return PageDoc(
        url="https://rahim.com.bd/", html=html, is_homepage=True, page_kind=PageKind.HOME
    )


@settings(max_examples=150, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(HTML)
def test_extractors_never_raise(html: str) -> None:
    doc = _doc(html)
    for email in extract_emails(doc):
        assert validate_email(email.email) == email.email
    for phone in extract_phones(doc, regions=("BD", "DE")):
        assert phone.e164.startswith("+")
    for social in extract_socials(doc):
        assert social.url.startswith("https://")
    detect_tech([parse_page(doc)], homepage_final_url=doc.url)


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=300))
def test_url_and_email_helpers_never_raise(text: str) -> None:
    parse_social_url(text)
    parse_social_url(text, base="https://rahim.com/")
    validate_email(text)
    repair_email(text)


def test_extractors_fast_on_large_pathological_input() -> None:
    units = [
        "a" * 60 + "@" + "b.c" * 80 + " ",
        "a@" * 150 + " ",
        "x [at] y [dot] " * 20,
        "a at b dot c dot " * 10 + "\n",
        "01712345678 +49 30 1234567 " * 5,
        "https://facebook.com/" + "a" * 150 + " ",
        "12.03.2024 VAT 123 € 5,00 " * 4,
    ]
    for unit in units:
        text = (unit * (1_500_000 // len(unit) + 1))[:1_500_000]
        doc = _doc(f"<p>{text}</p>")
        started = time.perf_counter()
        page = parse_page(doc)
        emails_from_parsed(page)
        phones_from_parsed(page, regions=("BD", "DE"))
        socials_from_parsed(page)
        assert time.perf_counter() - started < 10.0, unit[:20]
