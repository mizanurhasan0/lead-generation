"""``apply_mail_checks`` / ``DefaultMailCheckApplier`` (04-enrich.md section 11.3)."""

from datetime import UTC, datetime

from leadatlas.domain import (
    CheckOutcome,
    Contact,
    ContactFlag,
    ContactKind,
    EmailHost,
    EnrichMode,
    FetchStatus,
    MailCheck,
    SocialPlatform,
    WebsiteProfile,
)
from leadatlas.enrich.verify import DefaultMailCheckApplier, apply_mail_checks

OK: MailCheck = (CheckOutcome(succeeded=True, valid=True, exists=True, reason="mx"), EmailHost.ZOHO)
NULL: MailCheck = (
    CheckOutcome(succeeded=True, valid=True, exists=False, reason="null"),
    EmailHost.NONE,
)
BAD: MailCheck = (CheckOutcome(succeeded=True, valid=False, reason="syntax"), None)
TIMEOUT: MailCheck = (CheckOutcome(succeeded=False, reason="dns: timeout"), None)


def email(value: str, confidence: float, *flags: ContactFlag, official: bool = False) -> Contact:
    return Contact(
        kind=ContactKind.EMAIL,
        value=value,
        sources=("https://r.com/",),
        confidence=confidence,
        is_official=official,
        flags=frozenset(flags),
    )


PHONE = Contact(
    kind=ContactKind.PHONE, value="+8801712345678", sources=(), confidence=0.9, is_official=True
)
SOCIAL = Contact(
    kind=ContactKind.SOCIAL,
    platform=SocialPlatform.X,
    value="https://x.com/r",
    sources=(),
    confidence=0.9,
    is_official=True,
)


def profile(*contacts: Contact) -> WebsiteProfile:
    return WebsiteProfile(
        domain="r.com",
        start_url="https://r.com/",
        fetch_status=FetchStatus.HTTP,
        enrich_mode=EnrichMode.KEY_PAGES,
        pages_crawled=1,
        contacts=contacts,
        crawled_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_apply_mail_checks_flags_order_and_official() -> None:
    base = profile(
        email("info@dead.com", 0.95, official=True),
        email("sales@r.com", 0.8),
        email("x@slow.com", 0.7),
        PHONE,
        SOCIAL,
    )
    checks = {"dead.com": NULL, "r.com": OK, "slow.com": TIMEOUT}
    result = apply_mail_checks(base, checks, threshold=0.6)
    values = [c.value for c in result.contacts]
    assert values == ["sales@r.com", "x@slow.com", "info@dead.com", PHONE.value, SOCIAL.value]
    by_value = {c.value: c for c in result.contacts}
    assert ContactFlag.MX_OK in by_value["sales@r.com"].flags
    assert by_value["sales@r.com"].is_official
    assert ContactFlag.MX_FAIL in by_value["info@dead.com"].flags
    assert not by_value["info@dead.com"].is_official
    assert by_value["info@dead.com"].confidence == 0.95
    assert by_value["x@slow.com"].flags == frozenset()
    assert by_value[PHONE.value] == PHONE
    assert result.email_host is EmailHost.ZOHO
    # Ported from the crawl tests of the removed duplicate: only the first address is ever
    # official (``x@slow.com`` has the confidence and no flag), and nothing else is touched.
    emails = [c for c in result.contacts if c.kind is ContactKind.EMAIL]
    assert [c.is_official for c in emails] == [True, False, False]
    assert [c.flags for c in emails] == [
        frozenset({ContactFlag.MX_OK}),
        frozenset(),
        frozenset({ContactFlag.MX_FAIL}),
    ]
    assert [c.confidence for c in emails] == [0.8, 0.7, 0.95]
    assert by_value[SOCIAL.value] == SOCIAL


def test_failed_check_adds_no_flag_and_unknown_host() -> None:
    base = profile(email("a@slow.com", 0.9, ContactFlag.MX_OK, official=True))
    result = apply_mail_checks(base, {"slow.com": TIMEOUT}, threshold=0.6)
    assert result.contacts[0].flags == frozenset()
    assert result.contacts[0].is_official
    assert result.email_host is None


def test_invalid_domain_is_mx_fail_and_existing_flags_replaced() -> None:
    base = profile(email("a@bad.com", 0.9, ContactFlag.MX_OK, ContactFlag.ROLE))
    (contact,) = apply_mail_checks(base, {"bad.com": BAD}, threshold=0.6).contacts
    assert contact.flags == {ContactFlag.MX_FAIL, ContactFlag.ROLE}


def test_official_rules_threshold_and_disposable() -> None:
    low = apply_mail_checks(profile(email("a@r.com", 0.5)), {"r.com": OK}, threshold=0.6)
    assert not low.contacts[0].is_official
    disposable = profile(email("a@r.com", 0.9, ContactFlag.DISPOSABLE, official=True))
    assert not apply_mail_checks(disposable, {"r.com": OK}, threshold=0.6).contacts[0].is_official


def test_apply_mail_checks_is_idempotent_and_handles_no_email() -> None:
    base = profile(email("info@dead.com", 0.95), email("sales@r.com", 0.8))
    checks = {"dead.com": NULL, "r.com": OK}
    once = apply_mail_checks(base, checks, threshold=0.6)
    assert apply_mail_checks(once, checks, threshold=0.6) == once
    no_email = apply_mail_checks(profile(PHONE), checks, threshold=0.6)
    assert no_email.email_host is None
    assert no_email.contacts == (PHONE,)
    unchecked = apply_mail_checks(profile(email("a@r.com", 0.9)), {}, threshold=0.6)
    assert unchecked.email_host is None


def test_default_applier_uses_threshold() -> None:
    applier = DefaultMailCheckApplier(threshold=0.95)
    result = applier.apply(profile(email("a@r.com", 0.9)), {"r.com": OK})
    assert not result.contacts[0].is_official
    assert result.email_host is EmailHost.ZOHO


def test_default_applier_folds_the_mx_flags() -> None:
    """Ported from the crawl tests: the port implementation flags an invalid mail domain."""
    applier = DefaultMailCheckApplier(threshold=0.6)
    (contact,) = applier.apply(profile(email("z@bad.com", 0.9)), {"bad.com": BAD}).contacts
    assert contact.flags == frozenset({ContactFlag.MX_FAIL})
