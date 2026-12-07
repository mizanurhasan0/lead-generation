"""Profiles, validation, custom profiles and purity (03-coverage-scoring.md B3, B5)."""

import ast
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from leadatlas.domain import (
    Cms,
    ContactFlag,
    InvalidInput,
    PhoneLineType,
    Pixel,
    ScoreProfile,
    SocialPlatform,
    TechProfile,
    WebsiteKind,
)
from leadatlas.scoring import BUILTIN_PROFILES, SIGNAL_NAMES, WeightedScorer, validate_profile
from leadatlas.scoring.profiles import weight_violations
from tests.unit.scoring.golden import (
    ALL_FIELDS,
    LEAD_A,
    LEAD_B,
    email,
    lead,
    phone,
    place,
    site,
    social,
)

BEST_SITE = lead(
    place(rating=5.0, reviews=1_000, fields=ALL_FIELDS),
    kind=WebsiteKind.SITE,
    number=phone(PhoneLineType.MOBILE),
    website=site(
        contacts=(
            email("owner@best.example", ContactFlag.OWN_DOMAIN, ContactFlag.MX_OK),
            social(SocialPlatform.FACEBOOK),
            social(SocialPlatform.LINKEDIN),
        ),
        tech=TechProfile(
            cms=Cms.WORDPRESS,
            pixels=frozenset({Pixel.META, Pixel.GOOGLE_ADS, Pixel.TIKTOK, Pixel.GOOGLE_ANALYTICS}),
            mobile_friendly=True,
            https=True,
        ),
    ),
)
BEST_NO_SITE = lead(
    place(rating=5.0, reviews=1_000, fields=ALL_FIELDS),
    kind=WebsiteKind.NONE,
    number=phone(PhoneLineType.MOBILE),
)


def custom(name: str = "my_profile", **weights: object) -> ScoreProfile:
    """Build a profile without Pydantic validation, as untrusted stored data could arrive."""
    raw = cast("Mapping[str, int]", weights or {"phone": 100})  # may hold non-integers on purpose
    return ScoreProfile.model_construct(name=name, label="Mine", description="", weights=raw)


def test_max_reachable() -> None:
    scorer = WeightedScorer()
    assert scorer.score(BEST_SITE, "default").total == 100
    assert scorer.score(BEST_SITE, "runs_ads").total == 100
    assert scorer.score(BEST_SITE, "contactable").total == 100
    # needs_website reaches 100 only when the listing has no website (gap 1000) while two
    # social profiles are known; with consistent pipeline data (no crawl without a site) its
    # best is 95, because the social weight cannot be earned alongside a full gap.
    no_site_with_socials = BEST_NO_SITE.model_copy(
        update={"website": site(contacts=(social(SocialPlatform.X), social(SocialPlatform.TIKTOK)))}
    )
    assert scorer.score(no_site_with_socials, "needs_website").total == 100
    assert scorer.score(BEST_NO_SITE, "needs_website").total == 95


def test_builtin_profiles_valid() -> None:
    assert tuple(BUILTIN_PROFILES) == ("default", "needs_website", "runs_ads", "contactable")
    for profile in BUILTIN_PROFILES.values():
        assert weight_violations(profile) == []
        positive = sum(w for w in profile.weights.values() if w > 0)
        assert positive == 100
        assert profile.weights["closed"] == -100


def test_validate_profile_accepts_a_valid_custom_profile() -> None:
    profile = ScoreProfile(
        name="emails_first",
        label="Emails first",
        weights={"email_deliverable": 60, "phone": 40, "closed": -100},
    )
    assert validate_profile(profile) is profile


@pytest.mark.parametrize(
    ("profile", "fragment"),
    [
        (custom(nope=50, phone=50), "unknown signals nope; valid names are email_deliverable"),
        (custom(phone=100, closed=10), "penalty closed must be -100..0, got 10"),
        (custom(phone=110, rating=-10), "weight of phone must be 0..100, got 110"),
        (custom(phone=100, rating=-10), "weight of rating must be 0..100, got -10"),
        (custom(phone=99.5, rating=0.5), "weight of phone must be a whole number, got 99.5"),
        (custom(phone=90), "positive weights must sum to 100, got 90"),
        (custom("Bad Name"), "name 'Bad Name' must be 2..32 characters"),
        (custom("default"), "is a built-in profile; copy it under a new name"),
        (
            ScoreProfile.model_construct(
                name="ok_name", label="", description="", weights={"phone": 100}
            ),
            "label must be 1..60 characters",
        ),
        (
            ScoreProfile.model_construct(
                name="ok_name", label="x", description="d" * 301, weights={"phone": 100}
            ),
            "description must be at most 300 characters",
        ),
    ],
)
def test_validate_profile_errors(profile: ScoreProfile, fragment: str) -> None:
    with pytest.raises(InvalidInput, match="is invalid") as info:
        validate_profile(profile)
    assert fragment in str(info.value)


def test_validate_profile_reports_all_violations_together() -> None:
    with pytest.raises(InvalidInput) as info:
        validate_profile(custom("default", nope=1, phone=50, closed=5))
    message = str(info.value)
    for fragment in (
        "built-in profile",
        "unknown signals nope",
        "penalty closed",
        "sum to 100, got 50",
    ):
        assert fragment in message


def test_custom_profile_scoring() -> None:
    base = WeightedScorer()
    profile = ScoreProfile(
        name="phone_only", label="Phone only", weights={"phone": 100, "closed": -50}
    )
    scorer = base.with_custom([profile])
    assert scorer is not base
    assert base.profile_names() == ("default", "needs_website", "runs_ads", "contactable")
    assert scorer.profile_names() == (*base.profile_names(), "phone_only")
    result = scorer.score(LEAD_B, "phone_only")
    assert result.total == 50
    assert [(p.name, p.points, p.reason) for p in result.parts] == [
        ("phone", 50, "Landline or service number")
    ]
    with pytest.raises(InvalidInput):
        base.score(LEAD_B, "phone_only")
    assert scorer.score(LEAD_A, "default") == base.score(LEAD_A, "default")


def test_with_custom_replaces_earlier_custom_profiles() -> None:
    first = ScoreProfile(name="mine", label="v1", weights={"phone": 100})
    second = ScoreProfile(name="mine", label="v2", weights={"rating": 100})
    scorer = WeightedScorer().with_custom([first]).with_custom([second])
    assert scorer.profile_names().count("mine") == 1
    assert [p.name for p in scorer.score(LEAD_A, "mine").parts] == ["rating"]
    assert (
        WeightedScorer().with_custom([first]).with_custom([]).profile_names()[-1] == "contactable"
    )


def test_with_custom_rejects_bad_sets() -> None:
    good = ScoreProfile(name="mine", label="x", weights={"phone": 100})
    with pytest.raises(InvalidInput, match="given twice"):
        WeightedScorer().with_custom([good, good])
    with pytest.raises(InvalidInput, match="at most 20 custom profiles"):
        WeightedScorer().with_custom(
            [ScoreProfile(name=f"p{i:02d}", label="x", weights={"phone": 100}) for i in range(21)]
        )
    with pytest.raises(InvalidInput, match="built-in profile"):
        WeightedScorer().with_custom([custom("runs_ads")])
    base = WeightedScorer({**BUILTIN_PROFILES, "house": good.model_copy(update={"name": "house"})})
    with pytest.raises(InvalidInput, match="already a base profile"):
        base.with_custom([good.model_copy(update={"name": "house"})])


def test_scorer_rejects_invalid_base_profiles() -> None:
    with pytest.raises(InvalidInput, match="sum to 100"):
        WeightedScorer({"half": ScoreProfile(name="half", label="x", weights={"phone": 50})})
    with pytest.raises(InvalidInput, match="stored under the name 'other'"):
        WeightedScorer({"other": ScoreProfile(name="mine", label="x", weights={"phone": 100})})


def test_unknown_profile_raises() -> None:
    with pytest.raises(InvalidInput, match="Unknown score profile 'nope'; known profiles: default"):
        WeightedScorer().score(LEAD_A, "nope")


def test_signal_names_are_the_catalogue() -> None:
    assert len(SIGNAL_NAMES) == 18
    assert SIGNAL_NAMES[-3:] == ("website_mismatch", "email_undeliverable", "closed")


FORBIDDEN_MODULES = {"httpx", "asyncio", "random", "time", "socket", "os"}


def test_scorer_is_pure() -> None:
    package = Path(__file__).parents[3] / "src" / "leadatlas" / "scoring"
    for path in package.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                names = {(node.module or "").split(".")[0]}
            else:
                continue
            assert not names & FORBIDDEN_MODULES, path.name
            assert names <= {
                "leadatlas",
                "collections",
                "dataclasses",
                "enum",
                "math",
                "re",
                "types",
            }, path.name
        assert "datetime" not in source, path.name
        assert ".now(" not in source, path.name
