"""Scores and the lead read model (01-contracts.md sections 3.3 and 3.7)."""

from collections.abc import Mapping
from typing import Annotated

from pydantic import Field, StringConstraints

from leadatlas.domain.base import FREEZE_MAPPING, MAPPING_AS_DICT, DomainModel, UtcDatetime
from leadatlas.domain.enums import WebsiteKind
from leadatlas.domain.ids import BusinessId
from leadatlas.domain.models.contact import PhoneNumber, WebsiteProfile
from leadatlas.domain.models.place import Place

MAX_SCORE = 100
MAX_WEIGHT = 100
MAX_PROFILE_LABEL = 60
MAX_PROFILE_DESCRIPTION = 300

ProfileName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,31}$")]
"""Name of a score profile: lower case, starts with a letter, 2..32 characters."""

Weight = Annotated[int, Field(ge=-MAX_WEIGHT, le=MAX_WEIGHT)]


class ScorePart(DomainModel):
    """One contribution to a lead score, with a human-readable reason."""

    name: str
    points: int
    reason: str


class LeadScore(DomainModel):
    """A lead's score under one profile; ``total`` is 0..100."""

    total: int = Field(ge=0, le=MAX_SCORE)
    profile: str
    parts: tuple[ScorePart, ...]


class ScoreProfile(DomainModel):
    """Weights of the score signals under one name.

    Field limits are checked here; catalogue membership, signs and the sum rule are checked by
    ``scoring`` (03-coverage-scoring.md B3).
    """

    name: ProfileName
    label: str = Field(min_length=1, max_length=MAX_PROFILE_LABEL)
    description: str = Field(default="", max_length=MAX_PROFILE_DESCRIPTION)
    weights: Annotated[Mapping[str, Weight], FREEZE_MAPPING, MAPPING_AS_DICT] = Field(
        description="signal name to weight; a missing signal weighs 0"
    )


class LeadView(DomainModel):
    """A business joined with its website profile, contacts and score."""

    business_id: BusinessId
    place: Place = Field(description="latest merged values")
    phone: PhoneNumber | None = None
    website_kind: WebsiteKind
    website: WebsiteProfile | None = None
    distance_m: float | None = Field(
        default=None,
        ge=0.0,
        allow_inf_nan=False,
        description="from the job's center, in a job context",
    )
    in_area: bool | None = None
    score: LeadScore | None = None
    first_seen_at: UtcDatetime
    last_seen_at: UtcDatetime
