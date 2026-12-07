"""Aggregation, ordering, ``is_official`` and caps (04-enrich.md section 7)."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import phonenumbers

from leadatlas.domain import Contact, ContactFlag, ContactKind, PageKind, SocialPlatform
from leadatlas.enrich.extract.email_filters import email_flags
from leadatlas.enrich.extract.types import (
    EmailCandidate,
    Evidence,
    PhoneCandidate,
    PhoneSource,
    SocialCandidate,
    SocialSource,
)
from leadatlas.enrich.rank.scoring import (
    PAGE_WEIGHTS,
    RAW_ONLY_POINTS,
    confidence,
    credit_points,
    distinct_pages,
    email_points,
    handle_points,
    markup_points,
    page_points,
    phone_points,
)
from leadatlas.enrich.rank.similarity import SiteContext

MAX_SOURCES = 10
DEFAULT_MAX_PER_KIND = 10
DEFAULT_MAX_PER_PLATFORM = 3


Seen = tuple[int, int]
"""(page index in crawl order, document position on that page)."""


@dataclass(slots=True)
class _Group:
    value: str
    first_seen: Seen
    sightings: list[Evidence] = field(default_factory=list)
    raw_only: bool = True


@dataclass(frozen=True, slots=True)
class _Scored:
    value: str
    raw: int
    pages: int
    first_seen: Seen
    flags: frozenset[ContactFlag]
    sources: tuple[str, ...]

    def order(self) -> tuple[int, int, Seen, str]:
        return (-self.raw, -self.pages, self.first_seen, self.value)


def _group(items: Iterable[tuple[str, Evidence, bool]]) -> list[_Group]:
    """Group sightings by value; first-seen is crawl (page) order, then document order."""
    groups: dict[str, _Group] = {}
    pages: dict[str, int] = {}
    for value, evidence, raw_html in items:
        seen = (pages.setdefault(evidence.page_url, len(pages)), evidence.position)
        group = groups.setdefault(value, _Group(value, seen))
        group.first_seen = min(group.first_seen, seen)
        group.sightings.append(evidence)
        group.raw_only = group.raw_only and raw_html
    return list(groups.values())


def _common_flags(sightings: Sequence[Evidence]) -> set[ContactFlag]:
    flags: set[ContactFlag] = set()
    if any(e.from_href for e in sightings):
        flags.add(ContactFlag.FROM_HREF)
    if any(e.in_footer for e in sightings):
        flags.add(ContactFlag.IN_FOOTER)
    if any(e.is_homepage for e in sightings):
        flags.add(ContactFlag.ON_HOMEPAGE)
    if any(e.page_kind is PageKind.CONTACT for e in sightings):
        flags.add(ContactFlag.ON_CONTACT_PAGE)
    return flags


def _sources(sightings: Sequence[Evidence]) -> tuple[str, ...]:
    pages = list(distinct_pages(sightings).items())
    ordered = sorted(range(len(pages)), key=lambda i: (-PAGE_WEIGHTS[pages[i][1]], i))
    return tuple(pages[i][0] for i in ordered[:MAX_SOURCES])


def _scored(group: _Group, points: int, flags: set[ContactFlag], *, own: bool = False) -> _Scored:
    sightings = group.sightings
    raw = page_points(sightings) + markup_points(sightings) + points
    raw += credit_points(sightings, exempt=own)
    return _Scored(
        value=group.value,
        raw=raw,
        pages=len(distinct_pages(sightings)),
        first_seen=group.first_seen,
        flags=frozenset(flags | _common_flags(sightings)),
        sources=_sources(sightings),
    )


def _emails(emails: Sequence[EmailCandidate], site: SiteContext) -> list[_Scored]:
    keys, scored = site.keys(), []
    for group in _group((c.email, c.evidence, False) for c in emails):
        flags = email_flags(group.value, own_domains=site.own_domains)
        own = ContactFlag.OWN_DOMAIN in flags
        scored.append(_scored(group, email_points(group.value, flags, keys), set(flags), own=own))
    return scored


def _phone_kept(candidate: PhoneCandidate, markup: set[str], country: str | None) -> bool:
    """Acceptance rule A2 for national-form text numbers."""
    if candidate.source is not PhoneSource.TEXT or candidate.international:
        return True
    return candidate.region == country or candidate.evidence.labelled or candidate.e164 in markup


def _phone_scored(
    group: _Group, e164: str, region: str, site: SiteContext, extra: int = 0
) -> _Scored:
    listing = site.hints.phone_e164
    points = phone_points(e164, region, listing_e164=listing, regions=site.regions)
    flags = {ContactFlag.LISTING_MATCH} if listing == e164 else set()
    return _scored(group, points + extra, flags)


def _phones(phones: Sequence[PhoneCandidate], site: SiteContext) -> list[_Scored]:
    markup = {c.e164 for c in phones if c.source is not PhoneSource.TEXT}
    kept = [c for c in phones if _phone_kept(c, markup, site.hints.country_code)]
    regions = {c.e164: c.region for c in reversed(kept)}
    return [
        _phone_scored(group, group.value, regions[group.value], site)
        for group in _group((c.e164, c.evidence, False) for c in kept)
    ]


def _whatsapp_region(digits: str) -> str:
    try:
        number = phonenumbers.parse("+" + digits, None)
    except phonenumbers.NumberParseException:
        return ""
    return phonenumbers.region_code_for_number(number) or ""


def _socials(socials: Sequence[SocialCandidate], site: SiteContext) -> list[_Scored]:
    keys, scored = site.keys(), []
    handles = {c.url: (c.platform, c.handle) for c in socials}
    items = ((c.url, c.evidence, c.source is SocialSource.RAW_HTML) for c in socials)
    for group in _group(items):
        platform, handle = handles[group.value]
        if platform is SocialPlatform.WHATSAPP and handle.isdigit():
            extra = RAW_ONLY_POINTS if group.raw_only else 0
            region = _whatsapp_region(handle)
            scored.append(_phone_scored(group, "+" + handle, region, site, extra))
        else:
            points = handle_points(handle, keys, raw_only=group.raw_only)
            scored.append(_scored(group, points, set()))
    return scored


def _contacts(
    scored: list[_Scored],
    kind: ContactKind,
    *,
    platform: SocialPlatform | None,
    threshold: float,
    cap: int,
) -> list[Contact]:
    contacts = []
    for index, item in enumerate(sorted(scored, key=_Scored.order)[:cap]):
        score = confidence(item.raw)
        official = index == 0 and score >= threshold and ContactFlag.DISPOSABLE not in item.flags
        contacts.append(
            Contact(
                kind=kind,
                value=item.value,
                platform=platform,
                sources=item.sources,
                confidence=score,
                is_official=official,
                flags=item.flags,
            )
        )
    return contacts


def rank_contacts(  # noqa: PLR0913 - spec signature plus the two output caps
    emails: Sequence[EmailCandidate],
    phones: Sequence[PhoneCandidate],
    socials: Sequence[SocialCandidate],
    *,
    site: SiteContext,
    threshold: float,
    max_per_kind: int = DEFAULT_MAX_PER_KIND,
    max_per_platform: int = DEFAULT_MAX_PER_PLATFORM,
) -> tuple[Contact, ...]:
    """Aggregate candidates from every page (in crawl order) into ranked ``Contact`` values.

    Output: emails, then phones, then socials grouped by platform in declaration order. Only
    the best contact of each kind and platform can be official, and only when its confidence
    reaches ``threshold`` and it is not disposable. Pure and deterministic.
    """
    out = _contacts(
        _emails(emails, site), ContactKind.EMAIL, platform=None, threshold=threshold,
        cap=max_per_kind,
    )  # fmt: skip
    out += _contacts(
        _phones(phones, site), ContactKind.PHONE, platform=None, threshold=threshold,
        cap=max_per_kind,
    )  # fmt: skip
    for platform in SocialPlatform:
        mine = [c for c in socials if c.platform is platform]
        if mine:
            out += _contacts(
                _socials(mine, site), ContactKind.SOCIAL, platform=platform,
                threshold=threshold, cap=max_per_platform,
            )  # fmt: skip
    return tuple(out)
