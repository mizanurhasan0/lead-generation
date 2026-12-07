import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    CheckOutcome,
    Contact,
    ContactFlag,
    ContactKind,
    EnrichMode,
    ListingHints,
    PhoneLineType,
    PhoneNumber,
    ScoreProfile,
    SocialPlatform,
    WebsiteProfile,
)
from tests.fakes.factories import make_website_profile


def _contact(**overrides: object) -> Contact:
    fields: dict[str, object] = {
        "kind": ContactKind.EMAIL,
        "value": "info@acme.example",
        "platform": None,
        "sources": ("https://acme.example/",),
        "confidence": 0.9,
        "is_official": True,
        "flags": {ContactFlag.OWN_DOMAIN},
    }
    return Contact.model_validate({**fields, **overrides})


def test_phone_number_e164_and_region() -> None:
    phone = PhoneNumber(
        e164="+8801712345678",
        national="01712-345678",
        country_code="BD",
        line_type=PhoneLineType.MOBILE,
        is_valid=True,
    )
    assert phone.e164 == "+8801712345678"
    for bad in ("8801712345678", "+0123", "+12345678901234567"):
        with pytest.raises(ValidationError):
            PhoneNumber.model_validate({**phone.model_dump(), "e164": bad})


@pytest.mark.parametrize(
    ("succeeded", "valid", "exists"),
    [(True, True, True), (True, False, None), (True, None, None), (False, None, None)],
)
def test_check_outcome_valid_combinations(
    succeeded: bool, valid: bool | None, exists: bool | None
) -> None:
    outcome = CheckOutcome(succeeded=succeeded, valid=valid, exists=exists, reason=None)
    assert outcome.succeeded is succeeded


@pytest.mark.parametrize(("valid", "exists"), [(True, None), (None, False), (False, True)])
def test_check_outcome_not_succeeded_must_be_unknown(
    valid: bool | None, exists: bool | None
) -> None:
    with pytest.raises(ValidationError, match="did not succeed"):
        CheckOutcome(succeeded=False, valid=valid, exists=exists, reason="timeout")


def test_contact_platform_set_iff_social() -> None:
    social = _contact(
        kind=ContactKind.SOCIAL,
        value="https://www.facebook.com/acme",
        platform=SocialPlatform.FACEBOOK,
    )
    assert social.platform is SocialPlatform.FACEBOOK
    with pytest.raises(ValidationError, match="needs a platform"):
        _contact(kind=ContactKind.SOCIAL, platform=None)
    with pytest.raises(ValidationError, match="must not have a platform"):
        _contact(platform=SocialPlatform.X)


@pytest.mark.parametrize("confidence", [0.0, 1.0])
def test_contact_confidence_bounds_accepted(confidence: float) -> None:
    assert _contact(confidence=confidence).confidence == confidence


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_contact_confidence_bounds_rejected(confidence: float) -> None:
    with pytest.raises(ValidationError):
        _contact(confidence=confidence)


def test_contact_sources_at_most_ten() -> None:
    assert len(_contact(sources=[f"u{i}" for i in range(10)]).sources) == 10
    with pytest.raises(ValidationError):
        _contact(sources=[f"u{i}" for i in range(11)])


def test_contact_flags_are_frozenset() -> None:
    assert isinstance(_contact().flags, frozenset)


def test_listing_hints_validate_phone_and_country() -> None:
    hints = ListingHints(name="Acme", phone_e164="+15551234567", category=None, country_code="US")
    assert hints.country_code == "US"
    with pytest.raises(ValidationError):
        ListingHints(name="Acme", phone_e164=None, category=None, country_code="us")


def test_website_profile_domain_normalized() -> None:
    assert make_website_profile("acme.example").domain == "acme.example"
    for bad in ("Acme.example", "www.acme.example"):
        with pytest.raises(ValidationError, match="lower case"):
            make_website_profile(bad)


def test_website_profile_mismatch_has_no_contacts() -> None:
    assert make_website_profile(mismatch=True).contacts == ()
    with pytest.raises(ValidationError, match="mismatched"):
        make_website_profile(mismatch=True, contacts=[_contact()])


def test_website_profile_json_round_trip() -> None:
    profile = make_website_profile(
        contacts=[_contact()],
        tech={"cms": "wordpress", "pixels": ["meta"], "mobile_friendly": True, "https": True},
        email_host="google_workspace",
        pages_crawled=3,
    )
    assert WebsiteProfile.model_validate_json(profile.model_dump_json()) == profile
    with pytest.raises(ValidationError):
        make_website_profile(pages_crawled=-1)


def test_website_profile_enrich_mode() -> None:
    assert make_website_profile().enrich_mode is EnrichMode.KEY_PAGES
    assert make_website_profile(enrich_mode="deep").enrich_mode is EnrichMode.DEEP
    with pytest.raises(ValidationError, match="OFF"):
        make_website_profile(enrich_mode="off")


def test_optional_contact_fields_default_unknown() -> None:
    assert CheckOutcome(succeeded=False).reason is None
    hints = ListingHints(name="Acme")
    assert (hints.phone_e164, hints.category, hints.country_code) == (None, None, None)
    assert _contact(platform=None).flags == {ContactFlag.OWN_DOMAIN}


def test_score_profile_limits() -> None:
    profile = ScoreProfile(name="my_profile", label="Mine", weights={"phone": 100, "closed": -100})
    assert profile.description == ""
    assert profile.weights["closed"] == -100
    assert ScoreProfile.model_validate_json(profile.model_dump_json()) == profile
    for bad in (
        {"name": "1abc"},
        {"name": "A"},
        {"name": "x" * 33},
        {"label": ""},
        {"label": "x" * 61},
        {"description": "x" * 301},
        {"weights": {"phone": 101}},
        {"weights": {"phone": -101}},
    ):
        with pytest.raises(ValidationError):
            ScoreProfile.model_validate({**profile.model_dump(), **bad})
