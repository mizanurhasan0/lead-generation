"""The column registry: the only description of an exported lead (07-export-cli.md section 2).

Append-only (2.1): new columns go at the end with ``since = EXPORT_SCHEMA_VERSION + 1``; a
released column is never removed, renamed, retyped, reordered or moved between profiles. This
is the only module that names ``LeadView`` fields for output.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from leadatlas.domain import (
    Contact,
    ContactFlag,
    ContactKind,
    ExportProfile,
    FetchStatus,
    JsonValue,
    LeadView,
    PhoneNumber,
    Pixel,
    SocialPlatform,
    TechProfile,
    WebsiteProfile,
    Weekday,
)
from leadatlas.domain.selection import best_contact, ranked_contacts
from leadatlas.export.values import CellValue, ColType

EXPORT_SCHEMA_VERSION: Final = 1

LIST_MAX_ITEMS: Final = 10
CONTACTS_MAX: Final = 25
CONTACT_SOURCES_MAX: Final = 2
CONTACT_SOURCE_CHARS: Final = 200

type Getter = Callable[[LeadView], CellValue]


@dataclass(frozen=True, slots=True)
class ColumnDef:
    """One exported column: JSON key, human header, a pure total getter, type and profiles."""

    key: str
    header: str
    getter: Getter
    type: ColType
    profiles: frozenset[ExportProfile]
    decimals: int | None = None
    since: int = 1


_C = frozenset({ExportProfile.COMPACT, ExportProfile.FULL})
_F = frozenset({ExportProfile.FULL})


def _enum(value: StrEnum | None) -> str | None:
    return None if value is None else value.value


def _email(lead: LeadView) -> Contact | None:
    return best_contact(lead.website, ContactKind.EMAIL)


def _email_verified(lead: LeadView) -> bool | None:
    best = _email(lead)
    if best is None:
        return None
    if ContactFlag.MX_OK in best.flags:
        return True
    if ContactFlag.MX_FAIL in best.flags:
        return False
    return None


def _flags(contact: Contact) -> list[str]:
    return [flag.value for flag in ContactFlag if flag in contact.flags]


def _ranked_values(lead: LeadView, kind: ContactKind) -> tuple[str, ...]:
    return tuple(c.value for c in ranked_contacts(lead.website, kind)[:LIST_MAX_ITEMS])


def _social(platform: SocialPlatform) -> Getter:
    def get(lead: LeadView) -> str | None:
        best = best_contact(lead.website, ContactKind.SOCIAL, platform)
        return None if best is None else best.value

    return get


def _hours(lead: LeadView) -> JsonValue:
    hours = lead.place.hours
    if hours is None:
        return None
    return {day.value: list(hours[day]) for day in Weekday if day in hours}


def _attributes(lead: LeadView) -> JsonValue:
    attrs = lead.place.attributes
    return {group: list(attrs[group]) for group in sorted(attrs)}


def _score_parts(lead: LeadView) -> JsonValue:
    if lead.score is None:
        return None
    return [{"name": p.name, "points": p.points, "reason": p.reason} for p in lead.score.parts]


def _contact_json(c: Contact) -> dict[str, JsonValue]:
    return {
        "kind": c.kind.value,
        "value": c.value,
        "platform": _enum(c.platform),
        "confidence": round(c.confidence, 2),
        "official": c.is_official,
        "flags": _flags(c),
        "sources": [s[:CONTACT_SOURCE_CHARS] for s in c.sources[:CONTACT_SOURCES_MAX]],
    }


def _contacts(lead: LeadView) -> JsonValue:
    ordered = [c for kind in ContactKind for c in ranked_contacts(lead.website, kind)]
    return [_contact_json(c) for c in ordered[:CONTACTS_MAX]]


def _lat(lead: LeadView) -> float | None:
    return None if lead.place.location is None else lead.place.location.lat


def _lng(lead: LeadView) -> float | None:
    return None if lead.place.location is None else lead.place.location.lng


def _distance(lead: LeadView) -> int | None:
    return None if lead.distance_m is None else round(lead.distance_m)


def _website(get: Callable[[WebsiteProfile], CellValue]) -> Getter:
    """Wrap a getter of ``lead.website`` so a missing profile yields ``None``."""
    return lambda lead: None if lead.website is None else get(lead.website)


def _tech(get: Callable[[TechProfile], CellValue]) -> Getter:
    """Wrap a getter of ``lead.website.tech`` so a missing profile or tech yields ``None``."""
    return lambda lead: (
        None if lead.website is None or lead.website.tech is None else get(lead.website.tech)
    )


def _phone(get: Callable[[PhoneNumber], CellValue]) -> Getter:
    return lambda lead: None if lead.phone is None else get(lead.phone)


def _email_field(get: Callable[[Contact], CellValue]) -> Getter:
    def wrapped(lead: LeadView) -> CellValue:
        best = _email(lead)
        return None if best is None else get(best)

    return wrapped


def _col(  # noqa: PLR0913, PLR0917 - one positional per field keeps the table readable
    key: str,
    header: str,
    type_: ColType,
    profiles: frozenset[ExportProfile],
    getter: Getter,
    decimals: int | None = None,
) -> ColumnDef:
    return ColumnDef(key, header, getter, type_, profiles, decimals)


T, U, PH, ID, N, R, B, D, L, J = (
    ColType.TEXT,
    ColType.URL,
    ColType.PHONE,
    ColType.ID,
    ColType.INT,
    ColType.FLOAT,
    ColType.BOOL,
    ColType.DATETIME,
    ColType.LIST,
    ColType.JSON,
)

_SOCIAL_C = (
    ("facebook", "Facebook", SocialPlatform.FACEBOOK),
    ("instagram", "Instagram", SocialPlatform.INSTAGRAM),
    ("linkedin", "LinkedIn", SocialPlatform.LINKEDIN),
    ("whatsapp", "WhatsApp", SocialPlatform.WHATSAPP),
)
_SOCIAL_F = (
    ("youtube", "YouTube", SocialPlatform.YOUTUBE),
    ("tiktok", "TikTok", SocialPlatform.TIKTOK),
    ("x", "X", SocialPlatform.X),
    ("pinterest", "Pinterest", SocialPlatform.PINTEREST),
    ("telegram", "Telegram", SocialPlatform.TELEGRAM),
    ("threads", "Threads", SocialPlatform.THREADS),
    ("github", "GitHub", SocialPlatform.GITHUB),
)

COLUMNS: Final[tuple[ColumnDef, ...]] = (
    _col("name", "Name", T, _C, lambda v: v.place.name),
    _col("primary_category", "Category", T, _C, lambda v: v.place.primary_category),
    _col("phone", "Phone", PH, _C, _phone(lambda p: p.e164)),
    _col("phone_type", "Phone Type", T, _C, _phone(lambda p: _enum(p.line_type))),
    _col("email", "Email", T, _C, _email_field(lambda c: c.value)),
    _col("email_verified", "Email Verified", B, _C, _email_verified),
    _col("email_flags", "Email Flags", L, _C, _email_field(lambda c: tuple(_flags(c)))),
    _col("website_url", "Website", U, _C, lambda v: v.place.website_url),
    _col("website_kind", "Website Kind", T, _C, lambda v: _enum(v.website_kind)),
    _col("address", "Address", T, _C, lambda v: v.place.address.full),
    _col("city", "City", T, _C, lambda v: v.place.address.city),
    _col("country_code", "Country", T, _C, lambda v: v.place.address.country_code),
    _col("rating", "Rating", R, _C, lambda v: v.place.rating, decimals=1),
    _col("review_count", "Reviews", N, _C, lambda v: v.place.review_count),
    _col("score", "Score", N, _C, lambda v: None if v.score is None else v.score.total),
    *(_col(k, h, U, _C, _social(p)) for k, h, p in _SOCIAL_C),
    _col("maps_url", "Google Maps URL", U, _C, lambda v: v.place.maps_url),
    _col("place_id", "Place ID", ID, _C, lambda v: v.place.ids.place_id),
    # ---- FULL only (22..79)
    _col("business_id", "LeadAtlas ID", ID, _F, lambda v: str(v.business_id)),
    _col("cid", "CID", ID, _F, lambda v: v.place.ids.cid),
    _col("data_id", "Data ID", ID, _F, lambda v: v.place.ids.data_id),
    _col("categories", "All Categories", L, _F, lambda v: v.place.categories),
    _col("street", "Street", T, _F, lambda v: v.place.address.street),
    _col("postal_code", "Postal Code", ID, _F, lambda v: v.place.address.postal_code),
    _col("region", "Region", T, _F, lambda v: v.place.address.region),
    _col("latitude", "Latitude", R, _F, _lat, 7),
    _col("longitude", "Longitude", R, _F, _lng, 7),
    _col("plus_code", "Plus Code", T, _F, lambda v: v.place.plus_code),
    _col("timezone", "Timezone", T, _F, lambda v: v.place.timezone),
    _col("phone_national", "Phone (National)", PH, _F, _phone(lambda p: p.national)),
    _col("phone_region", "Phone Region", T, _F, _phone(lambda p: p.country_code)),
    _col("phone_valid", "Phone Valid", B, _F, _phone(lambda p: p.is_valid)),
    _col("phone_raw", "Phone (As Listed)", PH, _F, lambda v: v.place.phone_raw),
    _col("emails_all", "All Emails", L, _F, lambda v: _ranked_values(v, ContactKind.EMAIL)),
    _col("email_confidence", "Email Confidence", R, _F, _email_field(lambda c: c.confidence), 2),
    _col("email_official", "Email Official", B, _F, _email_field(lambda c: c.is_official)),
    _col("email_host", "Email Host", T, _F, _website(lambda w: _enum(w.email_host))),
    _col("website_phones", "Website Phones", L, _F, lambda v: _ranked_values(v, ContactKind.PHONE)),
    *(_col(k, h, U, _F, _social(p)) for k, h, p in _SOCIAL_F),
    _col("website_domain", "Website Domain", T, _F, _website(lambda w: w.domain)),
    _col("website_final_url", "Website Final URL", U, _F, _website(lambda w: w.final_url)),
    _col(
        "website_fetch_status",
        "Website Fetch Status",
        T,
        _F,
        _website(lambda w: _enum(w.fetch_status)),
    ),
    _col("website_pages_crawled", "Pages Crawled", N, _F, _website(lambda w: w.pages_crawled)),
    _col("website_title", "Website Title", T, _F, _website(lambda w: w.title)),
    _col("website_description", "Website Description", T, _F, _website(lambda w: w.description)),
    _col("website_mismatch", "Website Mismatch", B, _F, _website(lambda w: w.mismatch)),
    _col("website_error", "Website Error", T, _F, _website(lambda w: w.error)),
    _col("website_crawled_at", "Website Crawled At", D, _F, _website(lambda w: w.crawled_at)),
    _col("cms", "CMS", T, _F, _tech(lambda t: _enum(t.cms))),
    _col(
        "pixels",
        "Ad Pixels",
        L,
        _F,
        _tech(lambda t: tuple(p.value for p in Pixel if p in t.pixels)),
    ),
    _col("mobile_friendly", "Mobile Friendly", B, _F, _tech(lambda t: t.mobile_friendly)),
    _col("https", "HTTPS", B, _F, _tech(lambda t: t.https)),
    _col("price_level", "Price Level", T, _F, lambda v: v.place.price_level),
    _col("status_text", "Status", T, _F, lambda v: v.place.status_text),
    _col("description", "Description", T, _F, lambda v: v.place.description),
    _col("hours", "Opening Hours", J, _F, _hours),
    _col("attributes", "Attributes", J, _F, _attributes),
    _col("reservation_url", "Reservation URL", U, _F, lambda v: v.place.reservation_url),
    _col("order_url", "Order URL", U, _F, lambda v: v.place.order_url),
    _col("menu_url", "Menu URL", U, _F, lambda v: v.place.menu_url),
    _col("thumbnail_url", "Thumbnail URL", U, _F, lambda v: v.place.thumbnail_url),
    _col(
        "score_profile",
        "Score Profile",
        T,
        _F,
        lambda v: None if v.score is None else v.score.profile,
    ),
    _col("score_parts", "Score Breakdown", J, _F, _score_parts),
    _col("distance_m", "Distance (m)", N, _F, _distance),
    _col("in_area", "In Area", B, _F, lambda v: v.in_area),
    _col("source", "Source", T, _F, lambda v: _enum(v.place.source)),
    _col("fetched_at", "Fetched At", D, _F, lambda v: v.place.fetched_at),
    _col("first_seen_at", "First Seen", D, _F, lambda v: v.first_seen_at),
    _col("last_seen_at", "Last Seen", D, _F, lambda v: v.last_seen_at),
    _col("contacts", "All Contacts", J, _F, _contacts),
)

WEBSITE_OK_STATUSES: Final = frozenset({FetchStatus.HTTP, FetchStatus.RENDERED})
"""Fetch statuses that count as a crawled website (used by the CLI summary counters)."""


def select_columns(columns: tuple[ColumnDef, ...], profile: ExportProfile) -> tuple[ColumnDef, ...]:
    """The columns of ``profile`` from ``columns``, in registry order."""
    return tuple(col for col in columns if profile in col.profiles)


def columns_for(profile: ExportProfile) -> tuple[ColumnDef, ...]:
    """The registry's columns of ``profile``, in registry order."""
    return select_columns(COLUMNS, profile)
