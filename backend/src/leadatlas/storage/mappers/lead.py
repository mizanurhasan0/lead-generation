"""Assembly of ``LeadView`` from business, website, contact, result and score parts (05 8.2)."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from leadatlas.domain.enums import WebsiteKind
from leadatlas.domain.ids import BusinessId
from leadatlas.domain.models import LeadScore, LeadView, ScorePart
from leadatlas.storage.mappers.business import (
    business_id_of,
    record_to_phone,
    record_to_place,
    row_to_record,
)
from leadatlas.storage.mappers.website import STATE_COLUMNS, row_to_state, state_to_profile
from leadatlas.storage.records import BusinessRecord
from leadatlas.storage.website_rules import StoredContact, WebsiteState

WEBSITE_PREFIX = "w_"


def score_from_parts(profile: str, total: int, parts: Sequence[Mapping[Any, Any]]) -> LeadScore:
    """A stored score as ``LeadScore``."""
    return LeadScore(
        total=total,
        profile=profile,
        parts=tuple(ScorePart.model_validate(p) for p in parts),
    )


def score_to_parts(score: LeadScore) -> list[dict[str, Any]]:
    """The parts of ``score`` as stored in ``lead_score.parts``."""
    return [p.model_dump(mode="json") for p in score.parts]


def build_lead(  # noqa: PLR0913 - one argument per joined table
    rec: BusinessRecord,
    site: WebsiteState | None,
    contacts: Iterable[StoredContact],
    *,
    distance_m: float | None,
    in_area: bool | None,
    score: LeadScore | None,
) -> LeadView:
    """Join the parts of one lead; ``website`` is ``None`` when no profile is stored."""
    return LeadView(
        business_id=BusinessId(business_id_of(rec)),
        place=record_to_place(rec),
        phone=record_to_phone(rec),
        website_kind=WebsiteKind(rec.website_kind),
        website=None if site is None else state_to_profile(site, contacts),
        distance_m=distance_m,
        in_area=in_area,
        score=score,
        first_seen_at=rec.first_seen_at,
        last_seen_at=rec.last_seen_at,
    )


def row_to_site(row: Mapping[Any, Any]) -> WebsiteState | None:
    """The joined website part of a lead row (columns prefixed ``w_``), if any."""
    if row[f"{WEBSITE_PREFIX}id"] is None:
        return None
    return row_to_state({name: row[f"{WEBSITE_PREFIX}{name}"] for name in STATE_COLUMNS})


def row_to_lead(
    row: Mapping[Any, Any], contacts_by_website: Mapping[Any, Sequence[StoredContact]]
) -> LeadView:
    """One row of the lead page query plus the batch-loaded contacts."""
    site = row_to_site(row)
    score = None
    if row["ls_total"] is not None:
        score = score_from_parts(row["ls_profile"], row["ls_total"], row["ls_parts"])
    contacts = () if site is None else contacts_by_website.get(site.id, ())
    return build_lead(
        row_to_record(row),
        site,
        contacts,
        distance_m=row["jr_distance_m"],
        in_area=row["jr_in_area"],
        score=score,
    )
