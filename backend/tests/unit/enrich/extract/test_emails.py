"""Email extraction: sources, repairs, validation, junk filters and flags (04 section 6.1)."""

import time

import pytest

from leadatlas.domain import ContactFlag, PageKind
from leadatlas.enrich.extract import email_flags, extract_emails, junk_reason, validate_email
from leadatlas.enrich.extract.email_filters import repair_domain, repair_local
from leadatlas.enrich.extract.emails import decode_cfemail
from leadatlas.enrich.extract.types import EmailSource
from tests.unit.enrich.extract.helpers import page


def _cf(address: str, key: int = 0x5A) -> str:
    return f"{key:02x}" + "".join(f"{byte ^ key:02x}" for byte in address.encode())


def _found(body: str, **kwargs: object) -> dict[str, EmailSource]:
    return {c.email: c.source for c in extract_emails(page(body, **kwargs))}  # type: ignore[arg-type]


# ---------------------------------------------------------------- sources


def test_email_sources_mailto_decoding_and_query_stripping() -> None:
    body = '<a href=" MAILTO:Sales%40Rahim.com.bd?subject=x,bb@rahim.com.bd">m</a>'
    body += '<a href="mailto:aa@rahim.com.bd,cc@rahim.com.bd;dd@rahim.com.bd">m</a>'
    found = extract_emails(page(body))
    assert [c.email for c in found] == [
        "sales@rahim.com.bd",
        "aa@rahim.com.bd",
        "cc@rahim.com.bd",
        "dd@rahim.com.bd",
    ]
    assert all(c.source is EmailSource.MAILTO and c.evidence.from_href for c in found)


def test_email_sources_cloudflare_attribute_and_fragment() -> None:
    body = f'<span data-cfemail="{_cf("cf1@rahim.com.bd")}">[email protected]</span>'
    body += f'<a href="/cdn-cgi/l/email-protection#{_cf("cf2@rahim.com.bd", 0x11)}">x</a>'
    found = {c.email: c for c in extract_emails(page(body))}
    assert set(found) == {"cf1@rahim.com.bd", "cf2@rahim.com.bd"}
    assert found["cf2@rahim.com.bd"].evidence.from_href
    assert not found["cf1@rahim.com.bd"].evidence.from_href


@pytest.mark.parametrize("bad", ["", "abc", "zz" * 2, "1", "g" * 8, "ab" * 300])
def test_cfemail_rejects_bad_hex(bad: str) -> None:
    assert decode_cfemail(bad) is None


def test_cfemail_rejects_invalid_utf8() -> None:
    assert decode_cfemail("00ff") is None


def test_email_sources_jsonld_and_microdata() -> None:
    head = (
        '<script type="application/ld+json">{"@graph": [{"@type": "Organization",'
        ' "email": "mailto:office@rahim.com.bd", "contactPoint": [{"email": "cp@rahim.com.bd"}]},'
        ' {"@type": "Person", "email": "owner@rahim.com.bd"}]}</script>'
    )
    body = '<p itemprop="email">micro@rahim.com.bd</p>'
    body += '<meta itemprop="email" content="m2@rahim.com.bd">'
    found = extract_emails(page(body, head=head))
    structured = {c.email for c in found if c.source is EmailSource.JSONLD}
    assert structured == {
        "office@rahim.com.bd",
        "cp@rahim.com.bd",
        "micro@rahim.com.bd",
        "m2@rahim.com.bd",
    }
    assert all(c.evidence.in_structured for c in found if c.source is EmailSource.JSONLD)
    assert "owner@rahim.com.bd" not in {c.email for c in found}


def test_email_sources_attributes_and_meta() -> None:
    head = '<meta name="reply-to" content="reply@rahim.com.bd">'
    head += '<meta property="og:email" content="og@rahim.com.bd">'
    body = (
        '<span data-email="de@rahim.com.bd"></span><span data-mail="dm@rahim.com.bd"></span>'
        '<span data-user="joined" data-domain="rahim.com.bd"></span>'
    )
    assert _found(body, head=head) == {
        "reply@rahim.com.bd": EmailSource.ATTR,
        "og@rahim.com.bd": EmailSource.ATTR,
        "de@rahim.com.bd": EmailSource.ATTR,
        "dm@rahim.com.bd": EmailSource.ATTR,
        "joined@rahim.com.bd": EmailSource.ATTR,
    }


def test_email_two_pass_text_split_and_glued() -> None:
    body = (
        "<p>Write to <span>sales</span><span>@rahim.com.bd</span> today</p>"
        "<p><b>Email</b>info@rahim.com.bd<b>Phone</b> 123</p>"
        "<p>We<!-- x -->b@rahim.com.bd</p>"
        '<p>decoy <span style="display: none">hidden@rahim.com.bd</span>'
        "<span hidden>hidden2@rahim.com.bd</span></p>"
    )
    found = _found(body)
    assert "sales@rahim.com.bd" in found
    assert "info@rahim.com.bd" in found
    assert "emailinfo@rahim.com.bd" not in found
    assert "hidden@rahim.com.bd" not in found
    assert "hidden2@rahim.com.bd" not in found


def test_email_deobfuscation() -> None:
    body = (
        "<p>sales [at] rahim [dot] com</p><p>office(AT)rahim(punkt)de</p>"
        "<p>kontakt\uff20rahim\uff0ede</p><p>contacto {arroba} rahim {punto} es</p>"
        "<p>E-mail: hello at rahim dot com dot bd</p>"
        "<p>admin at rahim dot co dot uk</p>"
    )
    found = _found(body)
    assert found == {
        "sales@rahim.com": EmailSource.DEOBFUSCATED,
        "office@rahim.de": EmailSource.DEOBFUSCATED,
        "kontakt@rahim.de": EmailSource.DEOBFUSCATED,
        "contacto@rahim.es": EmailSource.DEOBFUSCATED,
        "hello@rahim.com.bd": EmailSource.DEOBFUSCATED,
        "admin@rahim.co.uk": EmailSource.DEOBFUSCATED,
    }


def test_full_match_guard() -> None:
    body = (
        "<p>Please look at rahim dot com for details</p>"
        "<p>We meet at noon dot com today</p><p>info at rahim dot notatld</p>"
        "<p>Look at example dot com</p>"
    )
    assert _found(body) == {}


def test_plain_address_is_not_duplicated_as_deobfuscated() -> None:
    assert _found("<p>info@rahim.com.bd or [at]</p>") == {"info@rahim.com.bd": EmailSource.TEXT}


def test_text_evidence_footer_and_credit() -> None:
    body = "<p>ab@rahim.com.bd</p><footer>Website by Pixel Studio: hi@pixel.io</footer>"
    found = {c.email: c.evidence for c in extract_emails(page(body))}
    assert not found["ab@rahim.com.bd"].in_footer
    assert found["hi@pixel.io"].in_footer
    assert found["hi@pixel.io"].in_credit
    assert not found["ab@rahim.com.bd"].in_credit


def test_anchor_credit_context() -> None:
    body = '<footer><div>Designed by <a href="mailto:xy@studio.io">Studio</a></div></footer>'
    (candidate,) = extract_emails(page(body))
    assert candidate.evidence.in_credit
    assert candidate.evidence.in_footer


def test_one_candidate_per_value_and_source_with_merged_flags() -> None:
    body = '<a href="mailto:ab@rahim.com.bd">1</a><footer><a href="mailto:ab@rahim.com.bd">2</a>'
    body += "</footer>"
    (candidate,) = extract_emails(page(body, kind=PageKind.CONTACT))
    assert candidate.evidence.in_footer
    assert candidate.evidence.page_kind is PageKind.CONTACT


def test_candidate_cap() -> None:
    body = " ".join(f"user{i}@rahim.com.bd" for i in range(300))
    assert len(extract_emails(page(f"<p>{body}</p>"))) == 200


# ---------------------------------------------------------------- repairs and validation


def test_email_repairs() -> None:
    assert repair_domain("site.comPhone") == "site.com"
    assert repair_domain("site.comtel") == "site.com"
    assert repair_domain("site.company") == "site.company"
    assert repair_domain("site.co.ukPhone") == "site.co.uk"
    assert repair_domain("site") == "site"
    assert repair_domain("site.zzzzz") == "site.zzzzz"
    assert repair_local("01712345678info") == "info"
    assert repair_local("12345info") == "12345info"
    assert repair_local("1234567a") == "1234567a"
    found = _found("<p>Call 01712345678info@rahim.com.bdPhone now</p>")
    assert found == {"info@rahim.com.bd": EmailSource.TEXT}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Info@Rahim.COM.bd", "info@rahim.com.bd"),
        ("a.b+tag@rahim.com", "a.b+tag@rahim.com"),
        ("info@bücher.de", "info@xn--bcher-kva.de"),
        ("a@b.c", None),
        (".a@rahim.com", None),
        ("a.@rahim.com", None),
        ("a..b@rahim.com", None),
        ("ü@rahim.com", None),
        ("a@www.rahim.com", None),
        ("a@rahim", None),
        ("a@rahim.notatld", None),
        ("a@@rahim.com", None),
        ("a" * 41 + "@rahim.com", None),
        ("a@" + "b" * 64 + ".com", None),
        ("a@co.uk", None),
        ("a@rah_im.com", None),
    ],
)
def test_validate_email(raw: str, expected: str | None) -> None:
    assert validate_email(raw) == expected


# ---------------------------------------------------------------- junk filters


@pytest.mark.parametrize(
    ("dropped", "kept", "reason"),
    [
        ("logo@site.png", "info@site.com", "f1_asset"),
        ("hero@2x.jpg", "team@2xu.com", "f1_asset"),
        ("icon@3x.io", "team@2xu.com", "f2_retina"),
        ("a@1.5x.io", "team@2xu.com", "f2_retina"),
        ("a1b2c3d4e5f6a7b8c9d0e1f2@o1.ingest.sentry.io", "cafe2020@site.com", "f3_hex_id"),
        ("deadbeefcafebabe@site.com", "cafe2020@site.com", "f3_hex_id"),
        ("123e4567-e89b-12d3-a456-426614174000@site.com", "cafe2020@site.com", "f3_hex_id"),
        ("yourname@gmail.com", "mail@site.com", "f4_placeholder"),
        ("noreply@site.com", "email@site.com", "f4_placeholder"),
        ("max.mustermann@site.de", "info@site.com", "f4_placeholder"),
        ("x@sentry.wixpress.com", "info@myexample.com", "f5_blocked_domain"),
        ("info@example.com", "info@myexample.com", "f5_blocked_domain"),
        ("1234567@site.com", "12345@qq.com", "f6_shape"),
        ("a@site.com", "ab@site.com", "f6_shape"),
    ],
)
def test_email_filters(dropped: str, kept: str, reason: str) -> None:
    assert junk_reason(dropped) == reason
    assert junk_reason(kept) is None


@pytest.mark.parametrize(
    "body",
    [
        "<p>logo@site.png</p>",
        "<p>hero@2x.jpg</p>",
        "<p>a1b2c3d4e5f6a7b8c9d0e1f2@o1.ingest.sentry.io</p>",
        "<p>yourname@gmail.com</p>",
        '<a href="mailto:x@sentry.wixpress.com">x</a>',
        "<p>1234567@site.com</p>",
    ],
    ids=["F1", "F2", "F3", "F4", "F5", "F6"],
)
def test_email_filter_examples_never_extracted(body: str) -> None:
    assert extract_emails(page(body)) == ()


def test_blocked_domain_is_suffix_not_substring() -> None:
    assert junk_reason("info@myexample.com") is None
    assert junk_reason("info@shop.example.com") == "f5_blocked_domain"
    assert junk_reason("info@notwix.com") is None


def test_blocked_domain_ignored_for_the_crawled_site_itself() -> None:
    assert junk_reason("press@wix.com", own_domain="wix.com") is None
    assert _found("<p>press@wix.com</p>", url="https://www.wix.com/about") == {
        "press@wix.com": EmailSource.TEXT
    }


# ---------------------------------------------------------------- flags


@pytest.mark.parametrize(
    ("email", "flags"),
    [
        ("info@rahim.com.bd", {ContactFlag.ROLE, ContactFlag.OWN_DOMAIN}),
        ("mail@rahim.com.bd", {ContactFlag.ROLE, ContactFlag.OWN_DOMAIN}),
        ("info2@rahim.com.bd", {ContactFlag.ROLE, ContactFlag.OWN_DOMAIN}),
        ("sales.dhaka@rahim.com.bd", {ContactFlag.ROLE, ContactFlag.OWN_DOMAIN}),
        ("customer-service@x.com", {ContactFlag.ROLE}),
        ("karim@gmail.com", {ContactFlag.FREE_MAIL}),
        ("karim@yahoo.co.uk", {ContactFlag.FREE_MAIL}),
        ("karim@outlook.de", {ContactFlag.FREE_MAIL}),
        ("karim@mailinator.com", {ContactFlag.DISPOSABLE}),
        ("karim@eu.yopmail.com", {ContactFlag.DISPOSABLE}),
        ("karim@shop.rahim.com.bd", {ContactFlag.OWN_DOMAIN}),
        ("karim@other.com", set()),
    ],
)
def test_email_flags(email: str, flags: set[ContactFlag]) -> None:
    assert email_flags(email, own_domains=frozenset({"rahim.com.bd"})) == flags


# ---------------------------------------------------------------- length guards


def test_email_scan_is_linear() -> None:
    adversarial = ("a" * 63 + "@") * 23_000 + " " + ("a." * 150 + " ") * 2_000
    adversarial += "@" * 200_000 + " x@" * 100_000
    started = time.perf_counter()
    extract_emails(page(f"<p>{adversarial[:1_500_000]}</p>"))
    assert time.perf_counter() - started < 10.0


def test_overlong_tokens_are_skipped() -> None:
    token = "x" * 400 + "info@rahim.com.bd"
    assert _found(f"<p>{token} ok@rahim.com.bd</p>") == {"ok@rahim.com.bd": EmailSource.TEXT}
