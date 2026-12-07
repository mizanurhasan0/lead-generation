"""Regression tests for the T1.4 review findings (each failed before its fix)."""

import time

import pytest

from leadatlas.domain import ListingHints, PageDoc, PageKind
from leadatlas.enrich.extract import extract_emails, extract_phones, parse_page, parse_social_url
from leadatlas.enrich.extract.dom_guard import MAX_DOM_DEPTH, MAX_TAGS, cap_html
from leadatlas.enrich.extract.email_filters import repair_domain
from leadatlas.enrich.rank import SiteContext, rank_contacts

ACME = "https://acmebakery.com/"


def _doc(body: str, url: str = ACME) -> PageDoc:
    html = f"<html><body>{body}</body></html>"
    return PageDoc(url=url, html=html, is_homepage=True, page_kind=PageKind.HOME)


def _emails(body: str) -> set[str]:
    return {c.email for c in extract_emails(_doc(body))}


# 1. bare-word at/dot must not turn sentences into addresses
@pytest.mark.parametrize(
    "body",
    [
        "<h2>Shop at acmebakery dot com</h2>",
        "<p>Look at acmebakery dot com</p>",
        "<p>Please look at acmebakery dot com for details</p>",
        "<p>Bakery at acmebakery dot com</p>",
    ],
)
def test_bare_word_sentences_are_not_addresses(body: str) -> None:
    assert _emails(body) == set()


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("<p>info at acmebakery dot com</p>", "info@acmebakery.com"),
        ("<p>k.rahman at acmebakery dot com</p>", "k.rahman@acmebakery.com"),
        ("<p>Email: Shop at acmebakery dot com</p>", "shop@acmebakery.com"),
    ],
)
def test_bare_word_addresses_still_found(body: str, expected: str) -> None:
    assert _emails(body) == {expected}


# 2. dotted and dashed national formats survive the pre-filters
@pytest.mark.parametrize(
    ("text", "region", "e164"),
    [
        ("Tél. : 01.23.45.67.89", "FR", "+33123456789"),
        ("Tel 01-42-68-53-00", "FR", "+33142685300"),
        ("Tel +33 1.42.68.53.00", "FR", "+33142685300"),
        ("Tel +39 02.12345678", "IT", "+390212345678"),
        ("Hotline 01712.345678", "BD", "+8801712345678"),
        ("Tel. 022 345.67.89", "CH", "+41223456789"),
    ],
)
def test_dotted_national_numbers_found(text: str, region: str, e164: str) -> None:
    found = {c.e164 for c in extract_phones(_doc(f"<p>{text}</p>"), regions=(region,))}
    assert found == {e164}


@pytest.mark.parametrize(
    "text",
    ["Stand 12.03.2024", "am 01-02-2023", "Version 1.4.2026", "52.520008, 13.404954"],
)
def test_dates_and_decimals_still_rejected(text: str) -> None:
    assert extract_phones(_doc(f"<p>{text}</p>"), regions=("DE", "FR")) == ()


# 3. deep nesting is capped before parsing
def test_deep_nesting_is_capped_and_fast() -> None:
    html = "<p>info@acmebakery.com</p>" + "<div>" * 130_000 + "late@acmebakery.com"
    doc = PageDoc(url=ACME, html=html, is_homepage=True, page_kind=PageKind.HOME)
    started = time.perf_counter()
    parsed = parse_page(doc)
    assert time.perf_counter() - started < 2.0
    assert "info@acmebakery.com" in parsed.visible_text
    assert {c.email for c in extract_emails(doc)} == {"info@acmebakery.com"}


def test_cap_html_rules() -> None:
    nested = "<div>" * (MAX_DOM_DEPTH + 5)
    assert cap_html(nested) == "<div>" * MAX_DOM_DEPTH
    flat = "<p>a<br><img src=x><li>b<span/>" * 1000
    assert cap_html(flat) == flat
    closed = "<div><b>x</b></div>" * 2000
    assert cap_html(closed) == closed
    script = "<script>" + "<div>" * 5000 + "</SCRIPT><p>ok</p>"
    assert cap_html(script) == script
    many = "<br>" * (MAX_TAGS + 10)
    assert len(cap_html(many)) == MAX_TAGS * 4
    assert cap_html("<a<a<a") == "<a<a<a"
    assert cap_html("<script>never closed <div>") == "<script>never closed <div>"


# 4. pass B is compared with every raw pass-A hit
def test_adjacent_spans_do_not_glue_addresses() -> None:
    body = "<p><span>a@acmebakery.com</span><span>b@acmebakery.com</span></p>"
    assert _emails(body) == set()
    body = "<p><span>ann@acmebakery.com</span><span>bob@acmebakery.com</span></p>"
    assert _emails(body) == {"ann@acmebakery.com", "bob@acmebakery.com"}


# 5. capitalised word glued after a complete domain
@pytest.mark.parametrize("word", ["Phone", "Tel", "Mobile", "Email", "Contact"])
def test_glued_capitalised_label_dropped(word: str) -> None:
    assert repair_domain(f"acmebakery.com.{word}") == "acmebakery.com"
    assert _emails(f"<p>info@acmebakery.com.{word} 123</p>") == {"info@acmebakery.com"}


def test_glued_label_rule_keeps_real_domains() -> None:
    assert repair_domain("acme.co.Uk") == "acme.co.Uk"
    assert repair_domain("Acme.Com") == "Acme.Com"
    assert repair_domain("mail.acmebakery.com") == "mail.acmebakery.com"


# 6. ties follow crawl order, then document order
def test_tie_break_uses_document_order() -> None:
    body = "<p>Write to sales@acmebakery.com</p><div data-email='team@acmebakery.com'></div>"
    site = SiteContext("acmebakery.com", "acmebakery.com", ListingHints(name="Acme"))
    contacts = rank_contacts(extract_emails(_doc(body)), (), (), site=site, threshold=0.6)
    assert [c.value for c in contacts] == ["sales@acmebakery.com", "team@acmebakery.com"]
    first = extract_emails(_doc("<p>zed@acmebakery.com</p>", ACME + "contact"))
    second = extract_emails(_doc("<p>abe@acmebakery.com</p>", ACME + "other"))
    ranked = rank_contacts((*first, *second), (), (), site=site, threshold=0.6)
    assert ranked[0].value == "zed@acmebakery.com"


# 7. LinkedIn slugs made only of dots, or with edge dots, are rejected
@pytest.mark.parametrize("slug", [".", "..", ".acme", "acme."])
def test_linkedin_dot_slugs_rejected(slug: str) -> None:
    assert parse_social_url(f"https://www.linkedin.com/company/{slug}") is None
