from leadatlas.domain import (
    Contact,
    ContactKind,
    SocialPlatform,
    best_contact,
    ranked_contacts,
)
from tests.fakes.factories import make_website_profile


def _contact(value: str, confidence: float, *, official: bool = False, **extra: object) -> Contact:
    fields: dict[str, object] = {
        "kind": ContactKind.EMAIL,
        "value": value,
        "sources": (),
        "confidence": confidence,
        "is_official": official,
    }
    return Contact.model_validate({**fields, **extra})


def test_ranking_official_then_confidence_then_value() -> None:
    contacts = (
        _contact("b@x.example", 0.9),
        _contact("a@x.example", 0.9),
        _contact("z@x.example", 0.7, official=True),
        _contact("c@x.example", 0.95),
    )
    site = make_website_profile(contacts=contacts)
    ranked = ranked_contacts(site, ContactKind.EMAIL)
    assert [c.value for c in ranked] == ["z@x.example", "c@x.example", "a@x.example", "b@x.example"]
    best = best_contact(site, ContactKind.EMAIL)
    assert best is not None
    assert best.value == "z@x.example"


def test_platform_filter_and_empty_cases() -> None:
    fb = _contact(
        "https://www.facebook.com/acme",
        0.8,
        kind=ContactKind.SOCIAL,
        platform=SocialPlatform.FACEBOOK,
    )
    ig = _contact(
        "https://www.instagram.com/acme",
        0.9,
        kind=ContactKind.SOCIAL,
        platform=SocialPlatform.INSTAGRAM,
    )
    site = make_website_profile(contacts=(fb, ig))
    assert ranked_contacts(site, ContactKind.SOCIAL, SocialPlatform.FACEBOOK) == (fb,)
    assert len(ranked_contacts(site, ContactKind.SOCIAL)) == 2
    assert best_contact(site, ContactKind.PHONE) is None
    assert ranked_contacts(None, ContactKind.EMAIL) == ()
    assert best_contact(make_website_profile(mismatch=True), ContactKind.EMAIL) is None
