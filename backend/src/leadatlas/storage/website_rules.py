"""Website save and freshness rules (05-storage.md 5.1, 5.2). Pure.

A crawl is *replacing* when it fetched HTML (``HTTP`` or ``RENDERED``) without a mismatch; any
other crawl is *status-only* and leaves the snapshot and contacts untouched. Shared by the SQL
repository and the in-memory fake.
"""

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from leadatlas.domain.enums import ContactFlag, ContactKind, FetchStatus
from leadatlas.domain.models import Contact, WebsiteProfile
from leadatlas.storage.mappers.text import (
    DESCRIPTION_MAX,
    ERROR_MAX,
    URL_MAX,
    clip,
    opt_text,
    opt_url,
)

REPLACING = frozenset({FetchStatus.HTTP, FetchStatus.RENDERED})
CONCLUSIVE = frozenset(
    {
        FetchStatus.HTTP,
        FetchStatus.RENDERED,
        FetchStatus.TOO_LARGE,
        FetchStatus.NON_HTML,
        FetchStatus.UNSAFE_TARGET,
    }
)
MX_FLAGS = frozenset({str(ContactFlag.MX_OK), str(ContactFlag.MX_FAIL)})

type ContactKey = tuple[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebsiteState:
    """Column values of one ``website`` row (enum values as text)."""

    id: uuid.UUID | None = None
    domain: str
    start_url: str
    final_url: str | None = None
    fetch_status: str
    enrich_mode: str
    error: str | None = None
    mismatch: bool = False
    crawled_at: datetime
    last_success_at: datetime | None = None
    consecutive_failures: int = 0
    pages_crawled: int = 0
    title: str | None = None
    description: str | None = None
    cms: str | None = None
    pixels: tuple[str, ...] | None = None
    mobile_friendly: bool | None = None
    https: bool | None = None
    email_host: str | None = None
    email_count: int = 0
    verified_email_count: int = 0
    phone_count: int = 0
    social_count: int = 0
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredContact:
    """Column values of one ``contact`` row; ``retired_at is None`` means current."""

    kind: str
    value: str
    platform: str | None = None
    sources: tuple[str, ...] = ()
    confidence: float
    is_official: bool = False
    flags: tuple[str, ...] = ()
    first_seen_at: datetime
    last_seen_at: datetime
    retired_at: datetime | None = None

    @property
    def key(self) -> ContactKey:
        """Uniqueness key within a website."""
        return (self.kind, self.value)


@dataclass(frozen=True, slots=True)
class SaveOutcome:
    """New website state and the contact rows that must be written."""

    state: WebsiteState
    contacts: tuple[StoredContact, ...]


def is_replacing(profile: WebsiteProfile) -> bool:
    """Whether the crawl replaces the stored snapshot and contacts."""
    return profile.fetch_status in REPLACING and not profile.mismatch


def initial_state(profile: WebsiteProfile, now: datetime) -> WebsiteState:
    """The row inserted for a domain seen for the first time, before ``apply_save``."""
    return WebsiteState(
        domain=profile.domain,
        start_url=clip(profile.start_url, URL_MAX),
        fetch_status=str(profile.fetch_status),
        enrich_mode=str(profile.enrich_mode),
        crawled_at=profile.crawled_at,
        created_at=now,
        updated_at=now,
    )


def _contact_value(contact: Contact) -> str:
    return contact.value.lower() if contact.kind is ContactKind.EMAIL else contact.value


def _merged_contact(old: StoredContact | None, new: Contact, crawled_at: datetime) -> StoredContact:
    flags = {str(f) for f in new.flags}
    if old is not None and not flags & MX_FLAGS:
        flags |= set(old.flags) & MX_FLAGS  # verification survives a re-crawl (05 5.1)
    return StoredContact(
        kind=str(new.kind),
        value=_contact_value(new),
        platform=None if new.platform is None else str(new.platform),
        sources=tuple(clip(s, URL_MAX) for s in new.sources),
        confidence=new.confidence,
        is_official=new.is_official,
        flags=tuple(sorted(flags)),
        first_seen_at=crawled_at if old is None else min(old.first_seen_at, crawled_at),
        last_seen_at=crawled_at if old is None else max(old.last_seen_at, crawled_at),
        retired_at=None,
    )


def counters(contacts: Iterable[StoredContact]) -> dict[str, int]:
    """The four website counters over current contacts."""
    current = [c for c in contacts if c.retired_at is None]
    emails = [c for c in current if c.kind == ContactKind.EMAIL]
    return {
        "email_count": len(emails),
        "verified_email_count": sum(1 for c in emails if ContactFlag.MX_OK in c.flags),
        "phone_count": sum(1 for c in current if c.kind == ContactKind.PHONE),
        "social_count": sum(1 for c in current if c.kind == ContactKind.SOCIAL),
    }


def _status_fields(state: WebsiteState, profile: WebsiteProfile, now: datetime) -> WebsiteState:
    replacing = is_replacing(profile)
    return replace(
        state,
        fetch_status=str(profile.fetch_status),
        enrich_mode=str(profile.enrich_mode),
        error=opt_text(profile.error, ERROR_MAX),
        mismatch=profile.mismatch,
        crawled_at=profile.crawled_at,
        start_url=clip(profile.start_url, URL_MAX),
        final_url=opt_url(profile.final_url) or state.final_url,
        consecutive_failures=0 if replacing else state.consecutive_failures + 1,
        updated_at=now,
    )


def _snapshot(state: WebsiteState, profile: WebsiteProfile) -> WebsiteState:
    title = opt_text(profile.title)
    description = opt_text(profile.description, DESCRIPTION_MAX)
    host = None if profile.email_host is None else str(profile.email_host)
    state = replace(
        state,
        pages_crawled=profile.pages_crawled,
        last_success_at=profile.crawled_at,
        title=title if title is not None else state.title,
        description=description if description is not None else state.description,
        email_host=host if host is not None else state.email_host,
    )
    tech = profile.tech
    if tech is None:
        return state
    return replace(
        state,
        cms=None if tech.cms is None else str(tech.cms),
        pixels=tuple(sorted(str(p) for p in tech.pixels)),
        mobile_friendly=tech.mobile_friendly,
        https=tech.https,
    )


def apply_save(
    state: WebsiteState,
    stored: Mapping[ContactKey, StoredContact],
    profile: WebsiteProfile,
    now: datetime,
    *,
    inserted: bool,
) -> SaveOutcome | None:
    """Apply one crawl to the stored row; ``None`` when an older result arrived late."""
    if not inserted and profile.crawled_at < state.crawled_at:
        return None
    new_state = _status_fields(state, profile, now)
    if not is_replacing(profile):
        return SaveOutcome(new_state, ())
    seen: dict[ContactKey, StoredContact] = {}
    for contact in profile.contacts:
        key = (str(contact.kind), _contact_value(contact))
        if key not in seen:
            seen[key] = _merged_contact(stored.get(key), contact, profile.crawled_at)
    changed = list(seen.values())
    if profile.pages_crawled >= state.pages_crawled:
        changed.extend(
            replace(old, retired_at=profile.crawled_at, is_official=False)
            for key, old in stored.items()
            if key not in seen and old.retired_at is None
        )
    after = {**stored, **{c.key: c for c in changed}}
    counts = counters(after.values())
    new_state = replace(
        _snapshot(new_state, profile),
        email_count=counts["email_count"],
        verified_email_count=counts["verified_email_count"],
        phone_count=counts["phone_count"],
        social_count=counts["social_count"],
    )
    return SaveOutcome(new_state, tuple(changed))


def freshness_ttl_s(fetch_status: str, max_age_s: int, failure_ttl_s: int) -> int:
    """Conclusive statuses use ``max_age_s``; others at most ``failure_ttl_s`` (D:X10)."""
    if FetchStatus(fetch_status) in CONCLUSIVE:
        return max_age_s
    return min(max_age_s, failure_ttl_s)


def is_fresh(state: WebsiteState, max_age_s: int, failure_ttl_s: int, now: datetime) -> bool:
    """Whether the latest attempt is recent enough to reuse."""
    if max_age_s <= 0:
        return False
    ttl = freshness_ttl_s(state.fetch_status, max_age_s, failure_ttl_s)
    return state.crawled_at >= now - timedelta(seconds=ttl)


def contact_sort_key(c: StoredContact) -> tuple[str, bool, float, str]:
    """Profile order: kind, official first, confidence descending, value."""
    return (c.kind, not c.is_official, -c.confidence, c.value)
