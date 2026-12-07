"""Built-in score profiles and validation of custom ones (03-coverage-scoring.md B3).

Profiles are data: adding one needs no code change outside this table or the profile store.
"""

import re
from collections.abc import Mapping
from types import MappingProxyType

from leadatlas.domain import InvalidInput, ScoreProfile
from leadatlas.domain.models.lead import MAX_PROFILE_DESCRIPTION, MAX_PROFILE_LABEL, MAX_WEIGHT
from leadatlas.scoring.signal_base import SignalKind
from leadatlas.scoring.signals import CATALOGUE, SIGNAL_NAMES

POSITIVE_SUM = 100
"""Positive weights of every profile sum to exactly this, so the raw score never exceeds 100."""
MAX_CUSTOM_PROFILES = 20
PROFILE_NAME = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
SIGNAL_KINDS: Mapping[str, SignalKind] = MappingProxyType({s.name: s.kind for s in CATALOGUE})

_BUILTINS = (
    ScoreProfile(
        name="default",
        label="Balanced",
        description="A reachable, reputable business with a working website.",
        weights={
            "email_deliverable": 22,
            "email_own_domain": 8,
            "email_personal": 5,
            "phone": 15,
            "social": 5,
            "rating": 10,
            "reviews": 10,
            "has_site": 8,
            "https": 3,
            "mobile_friendly": 3,
            "ad_pixels": 4,
            "analytics": 2,
            "completeness": 5,
            "website_mismatch": -15,
            "email_undeliverable": -10,
            "closed": -100,
        },
    ),
    ScoreProfile(
        name="needs_website",
        label="Needs a website",
        description=(
            "No site, a social-only page or an outdated site, with many reviews and a phone "
            "to call. A wrong listed website counts as an opportunity."
        ),
        weights={
            "phone": 20,
            "social": 5,
            "rating": 10,
            "reviews": 20,
            "website_gap": 40,
            "completeness": 5,
            "closed": -100,
        },
    ),
    ScoreProfile(
        name="runs_ads",
        label="Has ad pixels",
        description="Ad pixels installed on the site (installed tags, not live campaigns).",
        weights={
            "email_deliverable": 15,
            "phone": 5,
            "rating": 5,
            "reviews": 10,
            "has_site": 5,
            "cms": 5,
            "ad_pixels": 45,
            "analytics": 10,
            "website_mismatch": -30,
            "email_undeliverable": -5,
            "closed": -100,
        },
    ),
    ScoreProfile(
        name="contactable",
        label="Easy to contact",
        description="A verified email and a mobile number.",
        weights={
            "email_deliverable": 35,
            "email_own_domain": 10,
            "email_personal": 10,
            "phone": 35,
            "social": 5,
            "completeness": 5,
            "website_mismatch": -20,
            "email_undeliverable": -15,
            "closed": -100,
        },
    ),
)
BUILTIN_PROFILES: Mapping[str, ScoreProfile] = MappingProxyType({p.name: p for p in _BUILTINS})


def weight_violations(profile: ScoreProfile) -> list[str]:
    """Return every violation of rules 2 to 5 except the profile count (catalogue membership,
    integer weights, signs and ranges, the sum of 100, label and description lengths)."""
    problems: list[str] = []
    unknown = sorted(k for k in profile.weights if k not in SIGNAL_KINDS)
    if unknown:
        problems.append(
            f"unknown signals {', '.join(unknown)}; valid names are {', '.join(SIGNAL_NAMES)}"
        )
    positive_sum = 0
    for name, weight in profile.weights.items():
        kind = SIGNAL_KINDS.get(name)
        if type(weight) is not int:
            problems.append(f"weight of {name} must be a whole number, got {weight!r}")
            continue
        if kind is SignalKind.POSITIVE:
            positive_sum += weight
            if not 0 <= weight <= MAX_WEIGHT:
                problems.append(f"weight of {name} must be 0..{MAX_WEIGHT}, got {weight}")
        elif kind is SignalKind.PENALTY and not -MAX_WEIGHT <= weight <= 0:
            problems.append(f"penalty {name} must be -{MAX_WEIGHT}..0, got {weight}")
    if positive_sum != POSITIVE_SUM:
        problems.append(f"positive weights must sum to {POSITIVE_SUM}, got {positive_sum}")
    if not 1 <= len(profile.label) <= MAX_PROFILE_LABEL:
        problems.append(f"label must be 1..{MAX_PROFILE_LABEL} characters")
    if len(profile.description) > MAX_PROFILE_DESCRIPTION:
        problems.append(f"description must be at most {MAX_PROFILE_DESCRIPTION} characters")
    return problems


def profile_violations(profile: ScoreProfile) -> list[str]:
    """Return every rule violation of a custom profile, the name rules first."""
    problems: list[str] = []
    if not PROFILE_NAME.fullmatch(profile.name):
        problems.append(
            f"name {profile.name!r} must be 2..32 characters of a-z, 0-9 and _, "
            "starting with a letter"
        )
    elif profile.name in BUILTIN_PROFILES:
        problems.append(
            f"name {profile.name!r} is a built-in profile; copy it under a new name to tune it"
        )
    return problems + weight_violations(profile)


def validate_profile(profile: ScoreProfile) -> ScoreProfile:
    """Return ``profile`` when it is a valid custom profile, else raise ``InvalidInput`` that
    lists every violation."""
    problems = profile_violations(profile)
    if problems:
        msg = f"Score profile {profile.name!r} is invalid: " + "; ".join(problems)
        raise InvalidInput(msg)
    return profile
