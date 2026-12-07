"""The signal catalogue (03-coverage-scoring.md B2). Order is normative.

Each signal maps ``LeadFacts`` to a value in permille (0..1000) and a reason that states facts
only. Unknown data yields 0 with a reason saying so; it is never a negative fact.
"""

import math
from collections.abc import Mapping
from types import MappingProxyType

from leadatlas.domain import (
    ContactFlag,
    PhoneLineType,
)
from leadatlas.scoring.facts import LeadFacts
from leadatlas.scoring.signal_base import FULL, HALF, Signal, SignalKind, SignalValue
from leadatlas.scoring.signals_site import (
    ad_pixels,
    analytics,
    cms,
    has_site,
    https,
    mobile_friendly,
    website_gap,
)


def email_deliverable(f: LeadFacts) -> SignalValue:
    """Usable email with a working mail domain."""
    if any(ContactFlag.MX_OK in c.flags for c in f.usable):
        return SignalValue(FULL, "Email with a working mail domain")
    if f.usable:
        return SignalValue(HALF, "Email found, mail domain not verified")
    return SignalValue(0, "No usable email")


def email_own_domain(f: LeadFacts) -> SignalValue:
    """Usable email on the business's own domain."""
    if any(ContactFlag.OWN_DOMAIN in c.flags for c in f.usable):
        return SignalValue(FULL, "Email on the business's own domain")
    return SignalValue(0, "No own-domain email")


def email_personal(f: LeadFacts) -> SignalValue:
    """Usable named mailbox rather than a role address."""
    if any(ContactFlag.ROLE not in c.flags for c in f.usable):
        return SignalValue(FULL, "Named mailbox")
    if f.usable:
        return SignalValue(HALF, "Role mailbox only")
    return SignalValue(0, "No usable email")


PHONE_VALUES: Mapping[PhoneLineType, SignalValue] = MappingProxyType(
    {
        PhoneLineType.MOBILE: SignalValue(FULL, "Mobile number"),
        PhoneLineType.FIXED_OR_MOBILE: SignalValue(800, "Fixed-or-mobile number"),
        PhoneLineType.VOIP: SignalValue(600, "VoIP number"),
        PhoneLineType.FIXED_LINE: SignalValue(HALF, "Landline or service number"),
        PhoneLineType.TOLL_FREE: SignalValue(HALF, "Landline or service number"),
        PhoneLineType.UAN: SignalValue(HALF, "Landline or service number"),
    }
)
UNKNOWN_PHONE = SignalValue(300, "Phone with unknown line type")


def phone(f: LeadFacts) -> SignalValue:
    """Listing phone by line type, else a phone found on the website."""
    if f.listing_phone is not None:
        return PHONE_VALUES.get(f.listing_phone.line_type, UNKNOWN_PHONE)
    if f.has_phone_contact:
        return UNKNOWN_PHONE
    return SignalValue(0, "No phone")


def social(f: LeadFacts) -> SignalValue:
    """Number of distinct social platforms."""
    if f.social_count >= 2:  # noqa: PLR2004 - "two or more" is the rule itself
        return SignalValue(FULL, f"{f.social_count} social profiles")
    if f.social_count == 1:
        return SignalValue(700, "1 social profile")
    return SignalValue(0, "No social profile")


RATING_FLOOR_X10 = 30
"""Rating 3.0 scores 0; the line reaches 1000 at 4.5 (15 tenths later)."""
RATING_SPAN_X10 = 15


def rating_permille(rating: float) -> int:
    """Linear from rating 3.0 (0) to 4.5 (1000), on the rating rounded half up to 0.1."""
    r10 = math.floor(rating * 10 + 0.5)
    span = 2 * RATING_SPAN_X10
    return min(max((2 * FULL * (r10 - RATING_FLOOR_X10) + RATING_SPAN_X10) // span, 0), FULL)


def rating(f: LeadFacts) -> SignalValue:
    """Google rating."""
    if f.place.rating is None:
        return SignalValue(0, "No rating")
    return SignalValue(rating_permille(f.place.rating), f"Rating {f.place.rating:.1f}")


REVIEWS_FOR_FULL = 500


def reviews_permille(count: int) -> int:
    """Logarithmic in the review count; full marks at 500 reviews."""
    curve = FULL * math.log10(1 + count) / math.log10(1 + REVIEWS_FOR_FULL)
    return min(FULL, math.floor(curve + 0.5))


def reviews(f: LeadFacts) -> SignalValue:
    """Number of Google reviews."""
    count = f.place.review_count
    if count is None:
        return SignalValue(0, "No review count")
    return SignalValue(reviews_permille(count), f"{count} reviews")


COMPLETENESS_FIELDS = 5
COMPLETENESS_STEP = FULL // COMPLETENESS_FIELDS


def completeness(f: LeadFacts) -> SignalValue:
    """Share of key listing fields present."""
    p = f.place
    present = (
        p.phone_raw is not None,
        p.address.full is not None,
        p.primary_category is not None,
        bool(p.hours),
        p.location is not None,
    )
    k = sum(present)
    return SignalValue(
        COMPLETENESS_STEP * k, f"{k} of {COMPLETENESS_FIELDS} listing fields present"
    )


def website_mismatch(f: LeadFacts) -> SignalValue:
    """Penalty: the listed website belongs to someone else."""
    if f.website is not None and f.website.mismatch:
        return SignalValue(FULL, "Listed website does not match the business")
    return SignalValue(0, "")


def email_undeliverable(f: LeadFacts) -> SignalValue:
    """Penalty: emails exist but none is usable."""
    if f.emails and not f.usable:
        return SignalValue(FULL, "All emails fail the mail-domain check")
    return SignalValue(0, "")


TEMPORARILY_CLOSED = 300


def closed(f: LeadFacts) -> SignalValue:
    """Penalty: closed status (English text; the collector pins ``hl=en``)."""
    status = (f.place.status_text or "").casefold()
    if "permanently closed" in status:
        return SignalValue(FULL, "Permanently closed")
    if "temporarily closed" in status:
        return SignalValue(TEMPORARILY_CLOSED, "Temporarily closed")
    return SignalValue(0, "")


_P, _N = SignalKind.POSITIVE, SignalKind.PENALTY
CATALOGUE: tuple[Signal, ...] = (
    Signal("email_deliverable", _P, email_deliverable),
    Signal("email_own_domain", _P, email_own_domain),
    Signal("email_personal", _P, email_personal),
    Signal("phone", _P, phone),
    Signal("social", _P, social),
    Signal("rating", _P, rating),
    Signal("reviews", _P, reviews),
    Signal("has_site", _P, has_site),
    Signal("https", _P, https),
    Signal("mobile_friendly", _P, mobile_friendly),
    Signal("cms", _P, cms),
    Signal("ad_pixels", _P, ad_pixels),
    Signal("analytics", _P, analytics),
    Signal("website_gap", _P, website_gap),
    Signal("completeness", _P, completeness),
    Signal("website_mismatch", _N, website_mismatch),
    Signal("email_undeliverable", _N, email_undeliverable),
    Signal("closed", _N, closed),
)
SIGNAL_NAMES: tuple[str, ...] = tuple(s.name for s in CATALOGUE)
SIGNALS_BY_NAME: Mapping[str, Signal] = MappingProxyType({s.name: s for s in CATALOGUE})
