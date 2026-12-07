"""Raw score ``R = P + L + T`` and its mapping to a confidence (04-enrich.md section 7)."""

import math
from collections.abc import Sequence

from leadatlas.domain import ContactFlag, PageKind
from leadatlas.enrich.extract.email_filters import is_compliance
from leadatlas.enrich.extract.suffix import site_label
from leadatlas.enrich.extract.types import Evidence
from leadatlas.enrich.rank.similarity import Relation, best_relation

CONFIDENCE_MIDPOINT = 5.0
"""R at which confidence is 0.5; ``official_confidence_threshold`` is calibrated against it."""
CONFIDENCE_SCALE = 2.0
PAGE_POINTS_CAP = 8
PAGE_WEIGHTS: dict[PageKind, int] = {
    PageKind.HOME: 4,
    PageKind.CONTACT: 5,
    PageKind.LEGAL: 4,
    PageKind.ABOUT: 2,
    PageKind.OTHER: 1,
}
HREF_POINTS = 2
FOOTER_POINTS = 2
STRUCTURED_POINTS = 1
OWN_DOMAIN_POINTS = 5
LOCAL_MATCHES_SITE_POINTS = 3
ROLE_POINTS = 1
COMPLIANCE_POINTS = -2
FREE_MAIL_POINTS = -1
THIRD_PARTY_POINTS = -4
DISPOSABLE_POINTS = -6
LISTING_PHONE_POINTS = 6
LOCAL_REGION_POINTS = 2
FOREIGN_REGION_POINTS = -3
HANDLE_EQUAL_POINTS = 5
HANDLE_SIMILAR_POINTS = 3
RAW_ONLY_POINTS = -3
CREDIT_POINTS = -10


def confidence(raw: int) -> float:
    """Map a raw score to 0..1: ``round(1 / (1 + exp(-(R - 5) / 2)), 2)``."""
    return round(1.0 / (1.0 + math.exp(-(raw - CONFIDENCE_MIDPOINT) / CONFIDENCE_SCALE)), 2)


def distinct_pages(sightings: Sequence[Evidence]) -> dict[str, PageKind]:
    """Return page URL to page kind for every distinct page, in first-seen order."""
    pages: dict[str, PageKind] = {}
    for evidence in sightings:
        pages.setdefault(evidence.page_url, evidence.page_kind)
    return pages


def page_points(sightings: Sequence[Evidence]) -> int:
    """P: summed page weights over distinct pages, capped at 8."""
    total = sum(PAGE_WEIGHTS[kind] for kind in distinct_pages(sightings).values())
    return min(total, PAGE_POINTS_CAP)


def markup_points(sightings: Sequence[Evidence]) -> int:
    """L: href, footer and structured-data bonuses."""
    points = HREF_POINTS if any(e.from_href for e in sightings) else 0
    points += FOOTER_POINTS if any(e.in_footer for e in sightings) else 0
    return points + (STRUCTURED_POINTS if any(e.in_structured for e in sightings) else 0)


def credit_points(sightings: Sequence[Evidence], *, exempt: bool = False) -> int:
    """-10 when every sighting is in a vendor-credit context (``exempt`` for own-domain mail)."""
    return CREDIT_POINTS if not exempt and all(e.in_credit for e in sightings) else 0


def email_points(email: str, flags: frozenset[ContactFlag], keys: tuple[str, ...]) -> int:
    """T for an email address."""
    local, _, domain = email.partition("@")
    own = ContactFlag.OWN_DOMAIN in flags
    free = ContactFlag.FREE_MAIL in flags
    points = OWN_DOMAIN_POINTS if own else 0
    if not own and best_relation(local, keys) is not Relation.NONE:
        points += LOCAL_MATCHES_SITE_POINTS
    if is_compliance(email):
        points += COMPLIANCE_POINTS
    elif ContactFlag.ROLE in flags:
        points += ROLE_POINTS
    if free:
        points += FREE_MAIL_POINTS
    label = site_label(domain) or domain
    if not own and not free and best_relation(label, keys) is Relation.NONE:
        points += THIRD_PARTY_POINTS
    if ContactFlag.DISPOSABLE in flags:
        points += DISPOSABLE_POINTS
    return points


def phone_points(
    e164: str, region: str, *, listing_e164: str | None, regions: tuple[str, ...]
) -> int:
    """T for a phone number (also for a WhatsApp number)."""
    points = LISTING_PHONE_POINTS if listing_e164 is not None and e164 == listing_e164 else 0
    if region in regions:
        points += LOCAL_REGION_POINTS
    elif regions:
        points += FOREIGN_REGION_POINTS
    return points


def handle_points(handle: str, keys: tuple[str, ...], *, raw_only: bool) -> int:
    """T for a social handle (not a WhatsApp number)."""
    found = best_relation(handle, keys)
    points = {Relation.EQUAL: HANDLE_EQUAL_POINTS, Relation.SIMILAR: HANDLE_SIMILAR_POINTS}.get(
        found, 0
    )
    return points + (RAW_ONLY_POINTS if raw_only else 0)
