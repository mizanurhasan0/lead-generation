"""Ranking, confidence and ``is_official`` (04-enrich.md section 7)."""

import pytest

from leadatlas.domain import ContactFlag, ContactKind, ListingHints, PageKind, SocialPlatform
from leadatlas.enrich.extract.types import (
    EmailCandidate,
    EmailSource,
    PhoneCandidate,
    PhoneSource,
    SocialCandidate,
    SocialSource,
)
from leadatlas.enrich.rank import Relation, SiteContext, confidence, rank_contacts, relation
from tests.unit.enrich.extract.helpers import SITE, evidence

HOME, CONTACT, ABOUT, OTHER = SITE, SITE + "contact", SITE + "about", SITE + "x"
LISTING_PHONE = "+8801712345678"
CONTEXT = SiteContext(
    site_domain="rahimmotors.com.bd",
    input_domain="rahimmotors.com.bd",
    hints=ListingHints(name="Rahim Motors", phone_e164=LISTING_PHONE, country_code="BD"),
    regions=("BD",),
)


def _email(
    value: str, source: EmailSource, *sightings: tuple[str, PageKind, dict[str, bool]]
) -> list[EmailCandidate]:
    return [
        EmailCandidate(value, source, evidence(url, kind, **flags))
        for url, kind, flags in sightings
    ]


def _one(contacts: tuple[object, ...]) -> object:
    assert len(contacts) == 1
    return contacts[0]


def _rank_emails(candidates: list[EmailCandidate]) -> float:
    contact = rank_contacts(candidates, (), (), site=CONTEXT, threshold=0.6)[0]
    return contact.confidence


FOOTER_HREF = {"from_href": True, "in_footer": True}
CREDIT = {"from_href": True, "in_footer": True, "in_credit": True}


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        (
            _email(
                "info@rahimmotors.com.bd",
                EmailSource.MAILTO,
                (HOME, PageKind.HOME, FOOTER_HREF),
                (CONTACT, PageKind.CONTACT, FOOTER_HREF),
            ),
            1.00,
        ),
        (_email("rahimmotors@gmail.com", EmailSource.TEXT, (CONTACT, PageKind.CONTACT, {})), 0.73),
        (
            _email(
                "someone@gmail.com",
                EmailSource.MAILTO,
                (CONTACT, PageKind.CONTACT, {"from_href": True}),
            ),
            0.62,
        ),
        (_email("john1987@gmail.com", EmailSource.TEXT, (OTHER, PageKind.OTHER, {})), 0.08),
        (
            _email(
                "hello@pixelstudio.io",
                EmailSource.MAILTO,
                (HOME, PageKind.HOME, CREDIT),
                (CONTACT, PageKind.CONTACT, CREDIT),
                (ABOUT, PageKind.ABOUT, CREDIT),
            ),
            0.05,
        ),
    ],
    ids=["own_role_footer", "free_matching_local", "free_mailto", "free_unrelated", "credit"],
)
def test_rank_golden_cases_emails(candidates: list[EmailCandidate], expected: float) -> None:
    assert _rank_emails(candidates) == expected


def test_rank_golden_cases_phones() -> None:
    listing = PhoneCandidate(LISTING_PHONE, "BD", PhoneSource.TEL_HREF, evidence(from_href=True))
    national = PhoneCandidate(
        "+8801812345678", "BD", PhoneSource.TEXT, evidence(OTHER, PageKind.OTHER), False
    )
    contacts = rank_contacts((), (listing, national), (), site=CONTEXT, threshold=0.6)
    assert [(c.value, c.confidence) for c in contacts] == [
        (LISTING_PHONE, 0.99),
        ("+8801812345678", 0.27),
    ]
    assert ContactFlag.LISTING_MATCH in contacts[0].flags
    assert contacts[0].is_official
    assert not contacts[1].is_official


def test_rank_golden_cases_socials() -> None:
    insta = "https://www.instagram.com/rahimmotors"
    fb = "https://www.facebook.com/someshop"
    socials = (
        SocialCandidate(
            SocialPlatform.INSTAGRAM,
            insta,
            "rahimmotors",
            SocialSource.ANCHOR,
            evidence(HOME, PageKind.HOME, **FOOTER_HREF),
        ),
        SocialCandidate(
            SocialPlatform.INSTAGRAM,
            insta,
            "rahimmotors",
            SocialSource.ANCHOR,
            evidence(ABOUT, PageKind.ABOUT, **FOOTER_HREF),
        ),
        SocialCandidate(SocialPlatform.FACEBOOK, fb, "someshop", SocialSource.RAW_HTML, evidence()),
    )
    contacts = rank_contacts((), (), socials, site=CONTEXT, threshold=0.6)
    assert [(c.platform, c.value, c.confidence, c.is_official) for c in contacts] == [
        (SocialPlatform.FACEBOOK, fb, 0.12, False),
        (SocialPlatform.INSTAGRAM, insta, 0.99, True),
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (-1, 0.05),
        (0, 0.08),
        (2, 0.18),
        (3, 0.27),
        (4, 0.38),
        (5, 0.5),
        (6, 0.62),
        (7, 0.73),
        (8, 0.82),
        (10, 0.92),
        (12, 0.97),
        (14, 0.99),
        (18, 1.0),
    ],
)
def test_confidence_reference_values(raw: int, expected: float) -> None:
    assert confidence(raw) == expected


def test_official_needs_threshold() -> None:
    weak = _email("john1987@gmail.com", EmailSource.TEXT, (OTHER, PageKind.OTHER, {}))
    contacts = rank_contacts(weak, (), (), site=CONTEXT, threshold=0.6)
    assert not any(c.is_official for c in contacts)
    assert rank_contacts(weak, (), (), site=CONTEXT, threshold=0.05)[0].is_official


def test_disposable_is_never_official() -> None:
    disposable = _email(
        "rahimmotors@mailinator.com",
        EmailSource.MAILTO,
        (HOME, PageKind.HOME, FOOTER_HREF),
        (CONTACT, PageKind.CONTACT, FOOTER_HREF),
    )
    contact = rank_contacts(disposable, (), (), site=CONTEXT, threshold=0.0)[0]
    assert ContactFlag.DISPOSABLE in contact.flags
    assert not contact.is_official


def test_rank_tie_breaking() -> None:
    candidates = [
        EmailCandidate(
            "b@rahimmotors.com.bd", EmailSource.TEXT, evidence(OTHER, PageKind.OTHER).at(10)
        ),
        EmailCandidate(
            "a@rahimmotors.com.bd", EmailSource.TEXT, evidence(OTHER, PageKind.OTHER).at(20)
        ),
        *_email(
            "c@rahimmotors.com.bd",
            EmailSource.TEXT,
            (OTHER, PageKind.OTHER, {}),
            (SITE + "y", PageKind.OTHER, {}),
        ),
    ]
    contacts = rank_contacts(candidates, (), (), site=CONTEXT, threshold=0.6)
    # c: more distinct pages and higher R; then b before a by document position.
    assert [c.value for c in contacts] == [
        "c@rahimmotors.com.bd",
        "b@rahimmotors.com.bd",
        "a@rahimmotors.com.bd",
    ]
    assert [c.is_official for c in contacts] == [True, False, False]


def test_caps() -> None:
    emails = [
        EmailCandidate(
            f"user{i}@rahimmotors.com.bd", EmailSource.TEXT, evidence(f"{SITE}p{j}", PageKind.OTHER)
        )
        for i in range(12)
        for j in range(12)
    ]
    socials = [
        SocialCandidate(
            SocialPlatform.X, f"https://x.com/shop{i}", f"shop{i}", SocialSource.ANCHOR, evidence()
        )
        for i in range(5)
    ]
    contacts = rank_contacts(
        emails, (), socials, site=CONTEXT, threshold=0.6, max_per_kind=10, max_per_platform=3
    )
    assert sum(c.kind is ContactKind.EMAIL for c in contacts) == 10
    assert sum(c.platform is SocialPlatform.X for c in contacts) == 3
    assert all(len(c.sources) <= 10 for c in contacts)


def test_sources_ordered_by_page_weight_then_crawl_order() -> None:
    candidates = _email(
        "info@rahimmotors.com.bd",
        EmailSource.TEXT,
        (OTHER, PageKind.OTHER, {}),
        (ABOUT, PageKind.ABOUT, {}),
        (CONTACT, PageKind.CONTACT, {}),
        (HOME, PageKind.HOME, {}),
    )
    contact = rank_contacts(candidates, (), (), site=CONTEXT, threshold=0.6)[0]
    assert contact.sources == (CONTACT, HOME, ABOUT, OTHER)
    assert {ContactFlag.ON_CONTACT_PAGE, ContactFlag.ON_HOMEPAGE} <= contact.flags


def test_output_order_emails_phones_socials_by_platform() -> None:
    contacts = rank_contacts(
        _email("info@rahimmotors.com.bd", EmailSource.TEXT, (HOME, PageKind.HOME, {})),
        (PhoneCandidate(LISTING_PHONE, "BD", PhoneSource.TEL_HREF, evidence()),),
        (
            SocialCandidate(
                SocialPlatform.GITHUB,
                "https://github.com/rahim",
                "rahim",
                SocialSource.ANCHOR,
                evidence(),
            ),
            SocialCandidate(
                SocialPlatform.LINKEDIN,
                "https://www.linkedin.com/company/rahim",
                "rahim",
                SocialSource.ANCHOR,
                evidence(),
            ),
        ),
        site=CONTEXT,
        threshold=0.6,
    )
    assert [(c.kind, c.platform) for c in contacts] == [
        (ContactKind.EMAIL, None),
        (ContactKind.PHONE, None),
        (ContactKind.SOCIAL, SocialPlatform.LINKEDIN),
        (ContactKind.SOCIAL, SocialPlatform.GITHUB),
    ]


def test_national_text_phone_acceptance_rule_a2() -> None:
    foreign_ctx = SiteContext("shop.de", "shop.de", ListingHints(name="Shop"), regions=("DE",))
    unlabelled = PhoneCandidate("+49301234567", "DE", PhoneSource.TEXT, evidence(), False)
    labelled = PhoneCandidate(
        "+49301234568", "DE", PhoneSource.TEXT, evidence(labelled=True), False
    )
    confirmed = PhoneCandidate("+49301234569", "DE", PhoneSource.TEXT, evidence(), False)
    href = PhoneCandidate(
        "+49301234569", "DE", PhoneSource.TEL_HREF, evidence(SITE + "c", PageKind.CONTACT)
    )
    contacts = rank_contacts(
        (), (unlabelled, labelled, confirmed, href), (), site=foreign_ctx, threshold=0.6
    )
    assert {c.value for c in contacts} == {"+49301234568", "+49301234569"}
    hinted = SiteContext(
        "shop.com", "shop.com", ListingHints(name="Shop", country_code="DE"), ("DE",)
    )
    assert [c.value for c in rank_contacts((), (unlabelled,), (), site=hinted, threshold=0.6)] == [
        "+49301234567"
    ]


def test_foreign_phone_penalty_and_whatsapp_uses_phone_rows() -> None:
    foreign = PhoneCandidate("+4930123456", "DE", PhoneSource.TEL_HREF, evidence())
    local = PhoneCandidate("+8801812345678", "BD", PhoneSource.TEL_HREF, evidence())
    contacts = rank_contacts((), (foreign, local), (), site=CONTEXT, threshold=0.6)
    assert [c.value for c in contacts] == ["+8801812345678", "+4930123456"]
    assert contacts[1].confidence == confidence(4 + 0 - 3)
    wa = SocialCandidate(
        SocialPlatform.WHATSAPP,
        "https://wa.me/8801712345678",
        "8801712345678",
        SocialSource.ANCHOR,
        evidence(from_href=True),
    )
    contact = rank_contacts((), (), (wa,), site=CONTEXT, threshold=0.6)[0]
    assert contact.confidence == confidence(4 + 2 + 6 + 2)
    assert ContactFlag.LISTING_MATCH in contact.flags


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("rahimmotors", "rahimmotors", Relation.EQUAL),
        ("rahim", "rahimmotors", Relation.SIMILAR),
        ("rahimmotor", "rahimmotors", Relation.SIMILAR),
        ("abc", "xyz", Relation.NONE),
        ("abc", "abcd", Relation.SIMILAR),
        ("", "", Relation.NONE),
        ("someone", "motors", Relation.NONE),
    ],
)
def test_relation(a: str, b: str, expected: Relation) -> None:
    assert relation(a, b) is expected


def test_compliance_inbox_ranks_below_role() -> None:
    candidates = [
        *_email("privacy@rahimmotors.com.bd", EmailSource.TEXT, (HOME, PageKind.HOME, {})),
        *_email("sales@rahimmotors.com.bd", EmailSource.TEXT, (HOME, PageKind.HOME, {})),
    ]
    contacts = rank_contacts(candidates, (), (), site=CONTEXT, threshold=0.6)
    assert [c.value for c in contacts] == ["sales@rahimmotors.com.bd", "privacy@rahimmotors.com.bd"]
    assert contacts[0].confidence == confidence(4 + 5 + 1)
    assert contacts[1].confidence == confidence(4 + 5 - 2)
