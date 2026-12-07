"""``LeadFilter`` to SQL: joins, filters, sort expressions and keyset predicate (05 8.2-8.4).

Every value is a bind parameter; nothing is formatted into SQL text.
"""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import (
    Boolean,
    ColumnElement,
    DateTime,
    FromClause,
    Integer,
    Select,
    Text,
    and_,
    bindparam,
    cast,
    func,
    literal,
    literal_column,
    not_,
    null,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION

from leadatlas.domain.enums import LeadSort, WebsiteKind
from leadatlas.domain.models import LeadFilter
from leadatlas.storage.cursor import Position, lead_scope
from leadatlas.storage.mappers.lead import WEBSITE_PREFIX
from leadatlas.storage.mappers.website import STATE_COLUMNS
from leadatlas.storage.records import BUSINESS_COLUMNS
from leadatlas.storage.tables import (
    Business,
    ContactRow,
    JobResultRow,
    JobRow,
    LeadScoreRow,
    Website,
)

DEFAULT_PROFILE = "default"
SORT_KEY = "sort_key"
_KEY_TYPES: dict[LeadSort, Any] = {
    LeadSort.LAST_SEEN: DateTime(timezone=True),
    LeadSort.SCORE: Integer(),
    LeadSort.DISTANCE: DOUBLE_PRECISION(),
    LeadSort.RATING: DOUBLE_PRECISION(),
    LeadSort.REVIEW_COUNT: Integer(),
    LeadSort.NAME: Text(),
}


def escape_like(q: str) -> str:
    """Lower-case ``q`` and escape the LIKE metacharacters ``\\``, ``%`` and ``_``."""
    return q.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def profile_expr(flt: LeadFilter) -> ColumnElement[str]:
    """Score profile: the filter's, else the job's ``spec.score_profile``, else ``default``."""
    if flt.score_profile is not None:
        return literal(flt.score_profile, Text())
    if flt.job_id is not None:
        job_profile = (
            select(JobRow.spec["score_profile"].astext)
            .where(JobRow.id == bindparam("profile_job_id", flt.job_id))
            .scalar_subquery()
        )
        return func.coalesce(job_profile, literal(DEFAULT_PROFILE, Text()))
    return literal(DEFAULT_PROFILE, Text())


def lead_from(flt: LeadFilter) -> FromClause:
    """``business`` joined to its job result, website and score (each at most one row)."""
    source: FromClause = Business.__table__
    if flt.job_id is not None:
        source = source.join(
            JobResultRow.__table__,
            and_(JobResultRow.business_id == Business.id, JobResultRow.job_id == flt.job_id),
        )
    source = source.outerjoin(Website.__table__, Website.domain == Business.website_domain)
    return source.outerjoin(
        LeadScoreRow.__table__,
        and_(LeadScoreRow.business_id == Business.id, LeadScoreRow.profile == profile_expr(flt)),
    )


def sort_expr(sort: LeadSort) -> Any:
    """Never-null sort expression (05 8.4): unknown sorts lowest, distance farthest."""
    match sort:
        case LeadSort.LAST_SEEN:
            return Business.last_seen_at
        case LeadSort.SCORE:
            return func.coalesce(LeadScoreRow.total, -1)
        case LeadSort.DISTANCE:
            return func.coalesce(JobResultRow.distance_m, literal_column("'Infinity'::float8"))
        case LeadSort.RATING:
            return func.coalesce(Business.rating, -1)
        case LeadSort.REVIEW_COUNT:
            return func.coalesce(Business.review_count, -1)
        case LeadSort.NAME:
            return func.lower(Business.name.collate("C"))


def _count_positive(column: Any, flag: bool) -> ColumnElement[bool]:
    value = func.coalesce(column, 0)
    return value > 0 if flag else value == 0


def _either(condition: ColumnElement[bool], flag: bool) -> ColumnElement[bool]:
    return condition if flag else not_(condition)


def _contact_filters(flt: LeadFilter) -> list[ColumnElement[bool]]:
    clauses: list[ColumnElement[bool]] = []
    if flt.has_email is not None:
        clauses.append(_count_positive(Website.email_count, flt.has_email))
    if flt.has_verified_email is not None:
        clauses.append(_count_positive(Website.verified_email_count, flt.has_verified_email))
    if flt.has_phone is not None:
        phone = or_(Business.phone_e164.is_not(None), func.coalesce(Website.phone_count, 0) > 0)
        clauses.append(_either(phone, flt.has_phone))
    if flt.phone_line_type is not None:
        clauses.append(Business.phone_line_type.in_(sorted(map(str, flt.phone_line_type))))
    if flt.has_social is not None:
        social = or_(
            Business.website_kind == str(WebsiteKind.SOCIAL_ONLY),
            func.coalesce(Website.social_count, 0) > 0,
        )
        clauses.append(_either(social, flt.has_social))
    return clauses


def _site_filters(flt: LeadFilter) -> list[ColumnElement[bool]]:
    clauses: list[ColumnElement[bool]] = []
    if flt.has_website is not None:
        site = Business.website_kind == str(WebsiteKind.SITE)
        clauses.append(site if flt.has_website else Business.website_kind != str(WebsiteKind.SITE))
    if flt.website_kind is not None:
        clauses.append(Business.website_kind.in_(sorted(map(str, flt.website_kind))))
    if flt.has_pixels is True:
        clauses.append(func.cardinality(Website.pixels) > 0)
    elif flt.has_pixels is False:
        clauses.append(func.coalesce(func.cardinality(Website.pixels), 0) == 0)
    if flt.pixels is not None:
        wanted = cast(sorted(map(str, flt.pixels)), ARRAY(Text()))
        clauses.append(Website.pixels.overlap(wanted))
    if flt.cms is not None:
        clauses.append(Website.cms.in_(sorted(map(str, flt.cms))))
    return clauses


def _place_filters(flt: LeadFilter) -> list[ColumnElement[bool]]:
    clauses: list[ColumnElement[bool]] = []
    if flt.business_ids is not None:
        clauses.append(Business.id.in_(sorted(flt.business_ids)))
    if flt.q is not None:
        clauses.append(Business.search_text.like(f"%{escape_like(flt.q)}%", escape="\\"))
    if flt.country is not None:
        clauses.append(Business.country_code == flt.country)
    if flt.city is not None:
        clauses.append(func.lower(Business.city) == func.lower(literal(flt.city, Text())))
    if flt.category is not None:
        clauses.append(Business.categories_lc.contains([flt.category.lower()]))
    if flt.min_rating is not None:
        clauses.append(Business.rating >= flt.min_rating)
    if flt.min_reviews is not None:
        clauses.append(Business.review_count >= flt.min_reviews)
    if flt.bbox is not None:
        box = flt.bbox
        clauses.append(Business.lat.between(box.min_lat, box.max_lat))
        clauses.append(Business.lng.between(box.min_lng, box.max_lng))
    if flt.seen_after is not None:
        clauses.append(Business.last_seen_at >= flt.seen_after)
    return clauses


def _linked(*condition: ColumnElement[bool]) -> ColumnElement[bool]:
    """A correlated ``EXISTS (SELECT 1 FROM job_result WHERE ... )`` over a business's links."""
    return select(literal(1)).where(JobResultRow.business_id == Business.id, *condition).exists()


def _area_clauses(flt: LeadFilter) -> list[ColumnElement[bool]]:
    """The ``in_area`` clauses: the named job's own result, or with no job every linked job (W2-3).

    Without ``job_id``, ``True`` selects leads in area for at least one linked job and ``False``
    leads that are linked and in area for none; a lead with no link at all matches neither. Each
    form is a correlated ``EXISTS`` on ``job_result``, which is not joined without a job.
    """
    wanted = flt.in_area
    if wanted is None:
        return []
    if flt.job_id is not None:
        return [JobResultRow.in_area.is_(wanted)]
    in_area = _linked(JobResultRow.in_area.is_(True))
    if wanted:
        return [in_area]
    return [_linked(), not_(in_area)]


def lead_filters(flt: LeadFilter) -> list[ColumnElement[bool]]:
    """Every WHERE clause of ``flt`` (section 8.3), to be AND-ed."""
    clauses = [
        *_place_filters(flt),
        *_contact_filters(flt),
        *_site_filters(flt),
        *_area_clauses(flt),
    ]
    if flt.min_score is not None:
        clauses.append(LeadScoreRow.total >= flt.min_score)
    return clauses


def lead_columns(flt: LeadFilter) -> list[ColumnElement[Any]]:
    """Explicit column list: business columns, ``w_``-prefixed website columns, score, result."""
    table = Business.__table__.c
    cols: list[ColumnElement[Any]] = [table[name] for name in BUSINESS_COLUMNS]
    cols += [Website.__table__.c[n].label(f"{WEBSITE_PREFIX}{n}") for n in STATE_COLUMNS]
    cols += [
        LeadScoreRow.total.label("ls_total"),
        LeadScoreRow.parts.label("ls_parts"),
        LeadScoreRow.profile.label("ls_profile"),
    ]
    if flt.job_id is not None:
        cols += [
            JobResultRow.distance_m.label("jr_distance_m"),
            JobResultRow.in_area.label("jr_in_area"),
        ]
    else:
        cols += [
            cast(null(), DOUBLE_PRECISION()).label("jr_distance_m"),
            cast(null(), Boolean()).label("jr_in_area"),
        ]
    cols.append(sort_expr(flt.sort).label(SORT_KEY))
    return cols


def ordered_leads(flt: LeadFilter, after: Position | None) -> Select[Any]:
    """The lead query in sort order, continuing after ``after`` when given (no limit)."""
    expr = sort_expr(flt.sort)
    descending = lead_scope(flt).descending
    stmt = select(*lead_columns(flt)).select_from(lead_from(flt)).where(*lead_filters(flt))
    if after is not None:
        key = bindparam("cursor_key", after.key, type_=_KEY_TYPES[flt.sort])
        ident = bindparam("cursor_id", after.id, type_=Business.id.type)
        row = tuple_(expr, Business.id)
        stmt = stmt.where(row < tuple_(key, ident) if descending else row > tuple_(key, ident))
    if descending:
        return stmt.order_by(expr.desc(), Business.id.desc())
    return stmt.order_by(expr.asc(), Business.id.asc())


def page_statement(flt: LeadFilter, after: Position | None, limit: int) -> Select[Any]:
    """One page plus one extra row that tells whether a next page exists."""
    return ordered_leads(flt, after).limit(limit + 1)


def count_statement(flt: LeadFilter, cap: int) -> Select[Any]:
    """``count(*)`` over at most ``cap + 1`` matching rows."""
    inner = select(literal(1)).select_from(lead_from(flt)).where(*lead_filters(flt))
    return select(func.count()).select_from(inner.limit(cap + 1).subquery())


def contacts_statement(website_ids: Sequence[uuid.UUID]) -> Select[Any]:
    """All current contacts of the page's websites in profile order (one query per page)."""
    return (
        select(ContactRow.__table__)
        .where(ContactRow.website_id.in_(list(website_ids)), ContactRow.retired_at.is_(None))
        .order_by(
            ContactRow.website_id,
            ContactRow.kind,
            ContactRow.is_official.desc(),
            ContactRow.confidence.desc(),
            ContactRow.value,
        )
    )
