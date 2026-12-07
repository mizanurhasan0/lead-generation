"""The 20 golden results of 03-coverage-scoring.md B4: totals, part names, points and reasons."""

import pytest

from leadatlas.domain import LeadView
from leadatlas.scoring import BUILTIN_PROFILES, WeightedScorer
from tests.unit.scoring.golden import LEAD_A, LEAD_B, LEAD_C, LEAD_D, LEAD_D_CLOSED

SCORER = WeightedScorer()
NAMES = (
    "email_deliverable",
    "email_own_domain",
    "email_personal",
    "phone",
    "social",
    "rating",
    "reviews",
    "has_site",
    "https",
    "mobile_friendly",
    "cms",
    "ad_pixels",
    "analytics",
    "website_gap",
    "completeness",
)
NO_EMAIL = ("No usable email", "No own-domain email", "No usable email")
NO_TECH = ("No HTTPS or not checked", "Not mobile friendly or not checked", "CMS not detected")

# Signal values (permille) and reasons per lead, B4 "Signal values" table.
VALUES = {
    "A": (1000, 1000, 1000, 1000, 1000, 1000, 836, 1000, 1000, 1000, 1000, 900, 1000, 0, 1000),
    "B": (0, 0, 0, 500, 0, 933, 928, 0, 0, 0, 0, 0, 0, 1000, 1000),
    "C": (0, 0, 0, 1000, 700, 600, 616, 0, 0, 0, 0, 0, 0, 800, 800),
    "D": (0, 0, 0, 600, 0, 1000, 413, 1000, 0, 0, 0, 700, 0, 500, 800),
}
REASONS = {
    "A": (
        "Email with a working mail domain",
        "Email on the business's own domain",
        "Named mailbox",
        "Mobile number",
        "2 social profiles",
        "Rating 4.6",
        "180 reviews",
        "Website reachable",
        "HTTPS enabled",
        "Mobile friendly",
        "Built on WordPress",
        "Ad pixels: google_ads, meta",
        "Analytics installed",
        "Working website",
        "5 of 5 listing fields present",
    ),
    "B": (
        *NO_EMAIL,
        "Landline or service number",
        "No social profile",
        "Rating 4.4",
        "320 reviews",
        "No own website",
        *NO_TECH,
        "No ad pixels detected",
        "No analytics detected",
        "No website on the listing",
        "5 of 5 listing fields present",
    ),
    "C": (
        *NO_EMAIL,
        "Mobile number",
        "1 social profile",
        "Rating 3.9",
        "45 reviews",
        "No own website",
        *NO_TECH,
        "No ad pixels detected",
        "No analytics detected",
        "Only a social or directory page",
        "4 of 5 listing fields present",
    ),
    "D": (
        *NO_EMAIL,
        "VoIP number",
        "No social profile",
        "Rating 4.8",
        "12 reviews",
        "Website reachable",
        *NO_TECH,
        "Ad pixels: meta",
        "No analytics detected",
        "Site lacks HTTPS and mobile layout",
        "4 of 5 listing fields present",
    ),
}
TOTALS = {
    ("A", "default"): 98,
    ("A", "needs_website"): 57,
    ("A", "runs_ads"): 94,
    ("A", "contactable"): 100,
    ("B", "default"): 31,
    ("B", "needs_website"): 83,
    ("B", "runs_ads"): 17,
    ("B", "contactable"): 23,
    ("C", "default"): 35,
    ("C", "needs_website"): 78,
    ("C", "runs_ads"): 14,
    ("C", "contactable"): 43,
    ("D", "default"): 28,
    ("D", "needs_website"): 54,
    ("D", "runs_ads"): 44,
    ("D", "contactable"): 10,
}
LEADS: dict[str, LeadView] = {"A": LEAD_A, "B": LEAD_B, "C": LEAD_C, "D": LEAD_D}
UNDELIVERABLE = ("email_undeliverable", "All emails fail the mail-domain check")
UNDELIVERABLE_POINTS = {"default": -10, "needs_website": 0, "runs_ads": -5, "contactable": -15}
# Hand-checked points from the B4 arithmetic column, for the cases that round.
SPOT_POINTS = {
    ("A", "default", "ad_pixels"): 4,
    ("A", "needs_website", "reviews"): 17,
    ("A", "runs_ads", "ad_pixels"): 41,
    ("B", "default", "phone"): 8,
    ("B", "needs_website", "reviews"): 19,
    ("B", "runs_ads", "phone"): 3,
    ("B", "contactable", "phone"): 18,
    ("C", "default", "social"): 4,
    ("C", "needs_website", "website_gap"): 32,
    ("D", "default", "ad_pixels"): 3,
    ("D", "runs_ads", "ad_pixels"): 32,
    ("D", "contactable", "phone"): 21,
}


def expected_parts(lead: str, profile: str) -> list[tuple[str, int, str]]:
    weights = BUILTIN_PROFILES[profile].weights
    parts = []
    for name, value, reason in zip(NAMES, VALUES[lead], REASONS[lead], strict=True):
        weight = weights.get(name, 0)
        if weight > 0:
            parts.append((name, (weight * value + 500) // 1000, reason))
    if lead == "D" and UNDELIVERABLE_POINTS[profile] < 0:
        parts.append((UNDELIVERABLE[0], UNDELIVERABLE_POINTS[profile], UNDELIVERABLE[1]))
    return parts


@pytest.mark.parametrize(("lead", "profile"), sorted(TOTALS))
def test_golden_leads(lead: str, profile: str) -> None:
    result = SCORER.score(LEADS[lead], profile)
    assert result.total == TOTALS[(lead, profile)]
    assert result.profile == profile
    assert [(p.name, p.points, p.reason) for p in result.parts] == expected_parts(lead, profile)
    assert sum(p.points for p in result.parts) == result.total
    for (spot_lead, spot_profile, name), points in SPOT_POINTS.items():
        if (spot_lead, spot_profile) == (lead, profile):
            assert {p.name: p.points for p in result.parts}[name] == points


@pytest.mark.parametrize(
    ("profile", "raw"),
    [("default", -72), ("needs_website", -46), ("runs_ads", -56), ("contactable", -90)],
)
def test_golden_permanently_closed(profile: str, raw: int) -> None:
    result = SCORER.score(LEAD_D_CLOSED, profile)
    assert result.total == 0
    closed, floor = result.parts[-2], result.parts[-1]
    assert (closed.name, closed.points, closed.reason) == ("closed", -100, "Permanently closed")
    assert (floor.name, floor.points, floor.reason) == ("floor", -raw, "Score cannot go below 0")
    assert [(p.name, p.points, p.reason) for p in result.parts[:-2]] == expected_parts("D", profile)
    assert sum(p.points for p in result.parts) == 0
