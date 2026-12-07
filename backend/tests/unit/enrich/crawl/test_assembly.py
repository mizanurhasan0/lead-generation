# ruff: noqa: E501 - long rows in fmt-skipped test tables
"""Profile assembly, ``fetch_status`` precedence, mail checks and classification (04 section 11)."""

import pytest

from leadatlas.domain import (
    CheckOutcome,
    Contact,
    ContactFlag,
    ContactKind,
    EmailHost,
    EnrichMode,
    FetchStatus,
    MailCheck,
    Settings,
    SocialPlatform,
    WebsiteKind,
    WebsiteProfile,
)
from leadatlas.enrich import DefaultMailCheckApplier, DefaultWebsiteClassifier, apply_mail_checks
from leadatlas.enrich.crawl.assemble import (
    Outcome,
    build_profile,
    description_of,
    fallback_domain,
    title_of,
)
from leadatlas.enrich.crawl.state import PRECEDENCE, CrawlRun, Limits
from leadatlas.enrich.fetch.htmlinfo import scan_html
from tests.fakes import FakeClock


def _run(*outcomes: tuple[FetchStatus, str | None]) -> CrawlRun:
    clock = FakeClock()
    run = CrawlRun(
        EnrichMode.KEY_PAGES,
        Limits.for_mode(EnrichMode.KEY_PAGES, Settings()),
        clock,
        clock.now(),
        "x.com",
    )
    for status, error in outcomes:
        run.record(status, error)
    return run


def test_fetch_status_precedence() -> None:
    order = list(PRECEDENCE)
    for i, status in enumerate(order):
        later = [(s, f"e{j}") for j, s in enumerate(order[i:])][::-1]
        assert _run(*later).best_outcome()[0] is status
    assert _run().best_outcome() == (FetchStatus.BUDGET_EXHAUSTED, "budget: wall clock")
    run = _run(
        (FetchStatus.DNS_ERROR, "dns: no such host"), (FetchStatus.TIMEOUT, "timeout: total")
    )
    assert run.best_outcome() == (FetchStatus.TIMEOUT, "timeout: total")


def test_profile_fields() -> None:
    home = scan_html(
        "<title>  A   title </title><meta property='og:title' content='OG'>"
        "<meta property='og:description' content='  og   desc '>"
    )
    assert title_of(home) == "A title"
    assert description_of(home) == "og desc"
    assert title_of(scan_html("<meta property='og:title' content='OG'>")) == "OG"
    assert title_of(scan_html("<title> </title>")) is None
    assert title_of(None) is None
    assert description_of(None) is None
    assert len(title_of(scan_html("<title>" + "x" * 400 + "</title>")) or "") == 300
    assert fallback_domain("WWW.Host.example", "raw") == "host.example"
    assert fallback_domain("", " RAW input ") == "raw input"

    run = _run((FetchStatus.HTTP, None))
    run.site_blocked = "blocked: http 429"
    profile = build_profile(
        run, Outcome(start_url="https://x.com/", home=home, final_url="https://x.com/")
    )
    assert (profile.fetch_status, profile.error) == (FetchStatus.HTTP, "blocked: http 429")
    stopped = _run((FetchStatus.HTTP, None))
    stopped.stop("budget: wall clock")
    assert build_profile(stopped, Outcome(start_url="s", home=home)).error == "budget: wall clock"
    clean = build_profile(_run((FetchStatus.HTTP, None)), Outcome(start_url="s", home=home))
    assert clean.error is None
    csr = build_profile(_run((FetchStatus.BUDGET_EXHAUSTED, "csr: renderer disabled")),
                        Outcome(start_url="s", home=home, home_error="csr: renderer disabled"))  # fmt: skip
    assert (csr.fetch_status, csr.error) == (FetchStatus.BUDGET_EXHAUSTED, "csr: renderer disabled")


def _email(value: str, confidence: float = 0.9, *flags: ContactFlag) -> Contact:
    return Contact(kind=ContactKind.EMAIL, value=value, sources=("https://x.com/",),
                   confidence=confidence, is_official=False, flags=frozenset(flags))  # fmt: skip


def _profile(*contacts: Contact) -> WebsiteProfile:
    return WebsiteProfile(domain="x.com", start_url="https://x.com/", fetch_status=FetchStatus.HTTP,
                          enrich_mode=EnrichMode.KEY_PAGES, pages_crawled=1, contacts=contacts,
                          crawled_at=FakeClock().now())  # fmt: skip


OK: MailCheck = (
    CheckOutcome(succeeded=True, valid=True, exists=True, reason="mx: 1 records"),
    EmailHost.ZOHO,
)
NO_MAIL: MailCheck = (
    CheckOutcome(succeeded=True, valid=True, exists=False, reason="dns: nxdomain"),
    EmailHost.NONE,
)
TIMEOUT: MailCheck = (CheckOutcome(succeeded=False, reason="dns: timeout"), None)


def test_apply_mail_checks() -> None:
    social = Contact(kind=ContactKind.SOCIAL, value="https://x.com/s", platform=SocialPlatform.X,
                     sources=(), confidence=0.9, is_official=True)  # fmt: skip
    profile = _profile(_email("a@dead.com"), _email("b@x.com"), _email("c@slow.com"), social)
    checks = {"dead.com": NO_MAIL, "x.com": OK, "slow.com": TIMEOUT}
    result = apply_mail_checks(profile, checks, threshold=0.6)
    emails = [c for c in result.contacts if c.kind is ContactKind.EMAIL]
    assert [c.value for c in emails] == ["b@x.com", "c@slow.com", "a@dead.com"]
    assert [c.flags for c in emails] == [
        frozenset({ContactFlag.MX_OK}), frozenset(), frozenset({ContactFlag.MX_FAIL}),
    ]  # fmt: skip
    assert [c.is_official for c in emails] == [True, False, False]
    assert result.contacts[-1] == social
    assert result.email_host is EmailHost.ZOHO
    assert apply_mail_checks(result, checks, threshold=0.6) == result  # idempotent
    assert [c.confidence for c in emails] == [0.9, 0.9, 0.9]

    head_failed = apply_mail_checks(_profile(_email("c@slow.com")), checks, threshold=0.6)
    assert head_failed.email_host is None
    assert head_failed.contacts[0].flags == frozenset()
    weak = apply_mail_checks(_profile(_email("b@x.com", 0.5)), checks, threshold=0.6)
    assert not weak.contacts[0].is_official
    disposable = apply_mail_checks(
        _profile(_email("b@x.com", 0.9, ContactFlag.DISPOSABLE)), checks, threshold=0.6
    )
    assert not disposable.contacts[0].is_official
    assert apply_mail_checks(_profile(), checks, threshold=0.6).email_host is None
    unchecked = apply_mail_checks(_profile(_email("q@other.com")), checks, threshold=0.6)
    assert unchecked.email_host is None
    invalid: MailCheck = (
        CheckOutcome(succeeded=True, valid=False, reason="syntax: invalid domain"),
        None,
    )
    flagged = DefaultMailCheckApplier(0.6).apply(
        _profile(_email("z@bad.com")), {"bad.com": invalid}
    )
    assert flagged.contacts[0].flags == frozenset({ContactFlag.MX_FAIL})


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        (None, WebsiteKind.NONE),
        ("  ", WebsiteKind.NONE),
        ("ftp://x.com", WebsiteKind.INVALID),
        ("http://localhost/", WebsiteKind.INVALID),
        ("http://93.184.216.34/", WebsiteKind.INVALID),
        ("https://www.facebook.com/rahimmotors", WebsiteKind.SOCIAL_ONLY),
        ("https://wa.me/8801712345678", WebsiteKind.SOCIAL_ONLY),
        ("https://www.yelp.com/biz/x", WebsiteKind.DIRECTORY),
        ("https://linktr.ee/x", WebsiteKind.DIRECTORY),
        ("rahimmotors.com.bd", WebsiteKind.SITE),
        ("https://shop.myshopify.com/", WebsiteKind.SITE),
    ],
)
def test_website_classifier(url: str | None, kind: WebsiteKind) -> None:
    classifier = DefaultWebsiteClassifier()
    assert classifier.classify(url) is kind
    assert classifier.registrable_domain("https://www.rahimmotors.com.bd/x") == "rahimmotors.com.bd"
