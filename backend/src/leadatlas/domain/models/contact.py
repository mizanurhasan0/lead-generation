"""Normalized contact values and website profiles (01-contracts.md section 3.3)."""

from typing import Annotated, Self

from pydantic import Field, StringConstraints, model_validator

from leadatlas.domain.base import CountryCode, DomainModel, UtcDatetime
from leadatlas.domain.enums import (
    Cms,
    ContactFlag,
    ContactKind,
    EmailHost,
    EnrichMode,
    FetchStatus,
    PhoneLineType,
    Pixel,
    SocialPlatform,
)

MAX_CONTACT_SOURCES = 10

E164 = Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{1,14}$")]
"""A phone number in E.164 form, e.g. ``+8801712345678``."""

Confidence = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
"""A probability-like score in 0..1."""


class PhoneNumber(DomainModel):
    """A phone number parsed and normalized for one region."""

    e164: E164
    national: str
    country_code: CountryCode = Field(description='region, e.g. "BD"')
    line_type: PhoneLineType
    is_valid: bool


class CheckOutcome(DomainModel):
    """Result of a verification check; a check that could not run is distinct from a failure.

    Invariant: when ``succeeded`` is false, ``valid`` and ``exists`` are both ``None``.
    """

    succeeded: bool
    valid: bool | None = None
    exists: bool | None = None
    reason: str | None = None

    @model_validator(mode="after")
    def _check_unknown_when_not_succeeded(self) -> Self:
        if not self.succeeded and (self.valid is not None or self.exists is not None):
            msg = "a check that did not succeed must leave valid and exists as None"
            raise ValueError(msg)
        return self


MailCheck = tuple[CheckOutcome, EmailHost | None]
"""What ``DomainVerifier`` reports for one mail domain: the outcome and the mail host if known."""


class Contact(DomainModel):
    """An email, phone or social profile found on a website.

    ``platform`` is set exactly when ``kind`` is ``SOCIAL``.
    """

    kind: ContactKind
    value: str = Field(description="email lower case; phone E.164; social canonical URL")
    platform: SocialPlatform | None = None
    sources: tuple[str, ...] = Field(max_length=MAX_CONTACT_SOURCES)
    confidence: Confidence
    is_official: bool
    flags: frozenset[ContactFlag] = frozenset()

    @model_validator(mode="after")
    def _check_platform(self) -> Self:
        is_social = self.kind is ContactKind.SOCIAL
        if is_social and self.platform is None:
            msg = "a social contact needs a platform"
            raise ValueError(msg)
        if not is_social and self.platform is not None:
            msg = f"a {self.kind} contact must not have a platform"
            raise ValueError(msg)
        return self


class TechProfile(DomainModel):
    """Technology detected on a website."""

    cms: Cms | None = None
    pixels: frozenset[Pixel] = frozenset()
    mobile_friendly: bool | None = None
    https: bool | None = None


class ListingHints(DomainModel):
    """What the Maps listing tells the crawler about the business."""

    name: str
    phone_e164: E164 | None = None
    category: str | None = None
    country_code: CountryCode | None = None


class WebsiteProfile(DomainModel):
    """The cached result of crawling one registrable domain.

    When ``mismatch`` is set the wrong-website guard fired and ``contacts`` is empty.
    """

    domain: str = Field(description='registrable domain, lower case, no "www."')
    start_url: str
    final_url: str | None = None
    fetch_status: FetchStatus
    enrich_mode: EnrichMode = Field(description="depth the site was crawled with; never OFF")
    pages_crawled: int = Field(ge=0)
    title: str | None = None
    description: str | None = None
    contacts: tuple[Contact, ...]
    tech: TechProfile | None = None
    mismatch: bool = False
    email_host: EmailHost | None = None
    error: str | None = None
    crawled_at: UtcDatetime

    @model_validator(mode="after")
    def _check_invariants(self) -> Self:
        if self.domain != self.domain.lower() or self.domain.startswith("www."):
            msg = f"domain must be lower case without 'www.': {self.domain!r}"
            raise ValueError(msg)
        if self.enrich_mode is EnrichMode.OFF:
            msg = "a website profile cannot be crawled with enrich mode OFF"
            raise ValueError(msg)
        if self.mismatch and self.contacts:
            msg = "a mismatched website profile must not carry contacts"
            raise ValueError(msg)
        return self
