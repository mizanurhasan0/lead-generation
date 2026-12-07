"""In-memory evaluation of ``LeadFilter`` with the same semantics as ``storage.lead_query``."""

import math
import uuid
from dataclasses import dataclass
from datetime import datetime

from leadatlas.domain import LeadFilter, LeadScore, LeadSort, LeadView, WebsiteKind
from leadatlas.storage.cursor import KeyValue
from leadatlas.storage.lead_query import DEFAULT_PROFILE
from leadatlas.storage.mappers.lead import build_lead
from leadatlas.storage.records import BusinessRecord, categories_lc, search_text
from leadatlas.storage.website_rules import WebsiteState
from tests.fakes.repos_store import MemoryStore, ResultState


@dataclass(frozen=True, slots=True)
class LeadRow:
    """One joined lead row: business, website, job result and score.

    ``areas`` holds the ``in_area`` flag of every job result linked to the business; it is filled
    only for a job-less ``in_area`` filter (empty when the business is linked to no job).
    """

    rec: BusinessRecord
    site: WebsiteState | None
    result: ResultState | None
    score: LeadScore | None
    areas: frozenset[bool] = frozenset()

    @property
    def id(self) -> uuid.UUID:
        """The business id."""
        assert self.rec.id is not None
        return self.rec.id


def profile_for(flt: LeadFilter, store: MemoryStore) -> str:
    """Filter profile, else the job's ``spec.score_profile``, else ``default``."""
    if flt.score_profile is not None:
        return flt.score_profile
    if flt.job_id is not None and flt.job_id in store.jobs:
        return store.jobs[flt.job_id].spec.score_profile
    return DEFAULT_PROFILE


def _linked_areas(store: MemoryStore) -> dict[uuid.UUID, frozenset[bool]]:
    """Per business, the ``in_area`` flags of its job results (the SQL ``EXISTS`` subqueries)."""
    areas: dict[uuid.UUID, set[bool]] = {}
    for (_, bid), result in store.results.items():
        areas.setdefault(bid, set()).add(result.in_area)
    return {bid: frozenset(flags) for bid, flags in areas.items()}


def joined_rows(flt: LeadFilter, store: MemoryStore) -> list[LeadRow]:
    """Every business joined like the SQL query (inner join on the job when set)."""
    profile = profile_for(flt, store)
    areas = _linked_areas(store) if flt.job_id is None and flt.in_area is not None else {}
    rows = []
    for bid, rec in store.businesses.items():
        result = None
        if flt.job_id is not None:
            result = store.results.get((flt.job_id, bid))
            if result is None:
                continue
        site = None if rec.website_domain is None else store.websites.get(rec.website_domain)
        rows.append(
            LeadRow(
                rec, site, result, store.scores.get((bid, profile)), areas.get(bid, frozenset())
            )
        )
    return rows


def _flag(value: bool, wanted: bool | None) -> bool:
    return wanted is None or value is wanted


def _count(site: WebsiteState | None, name: str) -> int:
    return 0 if site is None else int(getattr(site, name))


def _contact_ok(flt: LeadFilter, row: LeadRow) -> bool:
    rec, site = row.rec, row.site
    has_phone = rec.phone_e164 is not None or _count(site, "phone_count") > 0
    has_social = rec.website_kind == WebsiteKind.SOCIAL_ONLY or _count(site, "social_count") > 0
    line_types = None if flt.phone_line_type is None else {str(t) for t in flt.phone_line_type}
    return (
        _flag(_count(site, "email_count") > 0, flt.has_email)
        and _flag(_count(site, "verified_email_count") > 0, flt.has_verified_email)
        and _flag(has_phone, flt.has_phone)
        and _flag(has_social, flt.has_social)
        and (line_types is None or rec.phone_line_type in line_types)
    )


def _site_ok(flt: LeadFilter, row: LeadRow) -> bool:
    rec, site = row.rec, row.site
    pixels = None if site is None else site.pixels
    if flt.has_pixels is not None and (bool(pixels) is not flt.has_pixels):
        return False
    if flt.pixels is not None and not (pixels and set(pixels) & {str(p) for p in flt.pixels}):
        return False
    if flt.cms is not None and (site is None or site.cms not in {str(c) for c in flt.cms}):
        return False
    kinds = None if flt.website_kind is None else {str(k) for k in flt.website_kind}
    return _flag(rec.website_kind == WebsiteKind.SITE, flt.has_website) and (
        kinds is None or rec.website_kind in kinds
    )


def _place_ok(flt: LeadFilter, rec: BusinessRecord) -> bool:  # noqa: PLR0911 - one per filter
    if flt.business_ids is not None and rec.id not in flt.business_ids:
        return False
    if flt.q is not None and flt.q.lower() not in search_text(rec):
        return False
    if flt.country is not None and rec.country_code != flt.country:
        return False
    if flt.city is not None and (rec.city is None or rec.city.lower() != flt.city.lower()):
        return False
    if flt.category is not None and flt.category.lower() not in categories_lc(rec):
        return False
    if flt.min_rating is not None and (rec.rating is None or rec.rating < flt.min_rating):
        return False
    if flt.min_reviews is not None and (
        rec.review_count is None or rec.review_count < flt.min_reviews
    ):
        return False
    if flt.seen_after is not None and rec.last_seen_at < flt.seen_after:
        return False
    if flt.bbox is not None:
        box = flt.bbox
        if rec.lat is None or rec.lng is None:
            return False
        return box.min_lat <= rec.lat <= box.max_lat and box.min_lng <= rec.lng <= box.max_lng
    return True


def _area_ok(flt: LeadFilter, row: LeadRow) -> bool:
    """``in_area``: the named job's own result, or with no job every linked job (W2-3).

    Without a job, ``True`` needs a linked job that says in area and ``False`` needs at least one
    link and none that says in area; a lead with no link at all matches neither.
    """
    if flt.in_area is None:
        return True
    if flt.job_id is not None:
        return row.result is not None and row.result.in_area is flt.in_area
    if flt.in_area:
        return True in row.areas
    return bool(row.areas) and True not in row.areas


def matches(flt: LeadFilter, row: LeadRow) -> bool:
    """Whether ``row`` passes every set filter of ``flt``."""
    if flt.min_score is not None and (row.score is None or row.score.total < flt.min_score):
        return False
    return (
        _area_ok(flt, row)
        and _place_ok(flt, row.rec)
        and _contact_ok(flt, row)
        and _site_ok(flt, row)
    )


def sort_key(sort: LeadSort, row: LeadRow) -> KeyValue:
    """The never-null sort value, as ``storage.lead_query.sort_expr`` computes it."""
    rec = row.rec
    match sort:
        case LeadSort.LAST_SEEN:
            value: int | float | str | datetime = rec.last_seen_at
        case LeadSort.SCORE:
            value = -1 if row.score is None else row.score.total
        case LeadSort.DISTANCE:
            distance = None if row.result is None else row.result.distance_m
            value = math.inf if distance is None else distance
        case LeadSort.RATING:
            value = -1.0 if rec.rating is None else rec.rating
        case LeadSort.REVIEW_COUNT:
            value = -1 if rec.review_count is None else rec.review_count
        case LeadSort.NAME:
            value = rec.name.lower()
    return value


def to_lead(row: LeadRow, store: MemoryStore) -> LeadView:
    """The joined row as a ``LeadView`` with its current contacts."""
    contacts = (
        () if row.site is None or row.site.id is None else store.contacts.get(row.site.id, {})
    )
    values = contacts.values() if isinstance(contacts, dict) else contacts
    return build_lead(
        row.rec,
        row.site,
        values,
        distance_m=None if row.result is None else row.result.distance_m,
        in_area=None if row.result is None else row.result.in_area,
        score=row.score,
    )
