"""Tables ``business`` and ``business_merge`` (05-storage.md 2.1, 2.2)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.domain.enums import PhoneLineType, PlaceSource, WebsiteKind
from leadatlas.storage.tables.base import Base, enum_check, lower_check
from leadatlas.storage.tables.types import (
    EMPTY_ARRAY,
    EMPTY_OBJECT,
    UUID_PK_DEFAULT,
    Boolean,
    Float,
    Integer,
    Json,
    Text,
    TextArray,
    Ts,
    Uuid,
)

SEARCH_TEXT_SQL = (
    "lower(name || ' ' || coalesce(address_full, '') || ' ' || coalesce(primary_category, ''))"
)
PHONE_GROUP_SQL = (
    "(phone_e164 IS NULL) = (phone_national IS NULL) "
    "AND (phone_e164 IS NULL) = (phone_region IS NULL) "
    "AND (phone_e164 IS NULL) = (phone_line_type IS NULL) "
    "AND (phone_e164 IS NULL) = (phone_valid IS NULL)"
)


class Business(Base):
    """One deduplicated real-world business across all jobs."""

    __tablename__ = "business"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    place_id: Mapped[str | None] = mapped_column(Text)
    cid: Mapped[str | None] = mapped_column(Text)
    data_id: Mapped[str | None] = mapped_column(Text)
    prior_ids: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    fingerprint: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    primary_category: Mapped[str | None] = mapped_column(Text)
    categories: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    categories_lc: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    address_full: Mapped[str | None] = mapped_column(Text)
    street: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    postal_code: Mapped[str | None] = mapped_column(Text)
    region: Mapped[str | None] = mapped_column(Text)
    country_code: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    phone_raw: Mapped[str | None] = mapped_column(Text)
    phone_e164: Mapped[str | None] = mapped_column(Text)
    phone_national: Mapped[str | None] = mapped_column(Text)
    phone_region: Mapped[str | None] = mapped_column(Text)
    phone_line_type: Mapped[str | None] = mapped_column(Text)
    phone_valid: Mapped[bool | None] = mapped_column(Boolean)
    website_url: Mapped[str | None] = mapped_column(Text)
    website_kind: Mapped[str] = mapped_column(Text, server_default=text("'none'"))
    website_domain: Mapped[str | None] = mapped_column(Text)
    rating: Mapped[float | None] = mapped_column(Float)
    review_count: Mapped[int | None] = mapped_column(Integer)
    price_level: Mapped[str | None] = mapped_column(Text)
    status_text: Mapped[str | None] = mapped_column(Text)
    plus_code: Mapped[str | None] = mapped_column(Text)
    timezone: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    maps_url: Mapped[str | None] = mapped_column(Text)
    reservation_url: Mapped[str | None] = mapped_column(Text)
    order_url: Mapped[str | None] = mapped_column(Text)
    menu_url: Mapped[str | None] = mapped_column(Text)
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    hours: Mapped[dict[str, Any] | None] = mapped_column(Json)
    attributes: Mapped[dict[str, Any]] = mapped_column(Json, server_default=EMPTY_OBJECT)
    last_source: Mapped[str] = mapped_column(Text)
    seen_count: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    detail_checked_at: Mapped[datetime | None] = mapped_column(Ts)
    first_seen_at: Mapped[datetime] = mapped_column(Ts)
    last_seen_at: Mapped[datetime] = mapped_column(Ts)
    updated_at: Mapped[datetime] = mapped_column(Ts)
    search_text: Mapped[str] = mapped_column(Text, Computed(SEARCH_TEXT_SQL, persisted=True))

    __table_args__ = (
        CheckConstraint("name <> ''", name="name_not_empty"),
        CheckConstraint("country_code ~ '^[A-Z]{2}$'", name="country_code_format"),
        CheckConstraint(
            "(lat IS NULL) = (lng IS NULL) AND lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180",
            name="location",
        ),
        CheckConstraint(PHONE_GROUP_SQL, name="phone_group"),
        CheckConstraint(
            "website_domain IS NULL OR website_kind = 'site'", name="website_domain_kind"
        ),
        lower_check("website_domain"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating_range"),
        CheckConstraint("review_count >= 0", name="review_count_range"),
        CheckConstraint("first_seen_at <= last_seen_at", name="seen_order"),
        enum_check("website_kind", WebsiteKind),
        enum_check("last_source", PlaceSource),
        enum_check("phone_line_type", PhoneLineType),
        Index(
            "uq_business_place_id",
            "place_id",
            unique=True,
            postgresql_where=text("place_id IS NOT NULL"),
        ),
        Index("uq_business_cid", "cid", unique=True, postgresql_where=text("cid IS NOT NULL")),
        Index(
            "uq_business_data_id",
            "data_id",
            unique=True,
            postgresql_where=text("data_id IS NOT NULL"),
        ),
        Index(
            "uq_business_fingerprint_idless",
            "fingerprint",
            unique=True,
            postgresql_where=text("place_id IS NULL AND cid IS NULL AND data_id IS NULL"),
        ),
        Index(
            "ix_business_fingerprint",
            "fingerprint",
            postgresql_where=text("fingerprint IS NOT NULL"),
        ),
        Index("ix_business_prior_ids", "prior_ids", postgresql_using="gin"),
        Index("ix_business_last_seen", "last_seen_at", "id"),
        Index("ix_business_rating_sort", text("(COALESCE(rating, -1))"), "id"),
        Index("ix_business_reviews_sort", text("(COALESCE(review_count, -1))"), "id"),
        Index("ix_business_name_sort", text('lower(name COLLATE "C")'), "id"),
        Index("ix_business_country_city", "country_code", text("lower(city)")),
        Index("ix_business_categories_lc", "categories_lc", postgresql_using="gin"),
        Index(
            "ix_business_search_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
        Index("ix_business_lat_lng", "lat", "lng"),
        Index(
            "ix_business_website_domain",
            "website_domain",
            postgresql_where=text("website_domain IS NOT NULL"),
        ),
    )


class BusinessMerge(Base):
    """A merged-away business id and the survivor it now resolves to (05 3.4)."""

    __tablename__ = "business_merge"

    old_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    new_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("business.id", ondelete="CASCADE"), index=True
    )
    merged_at: Mapped[datetime] = mapped_column(Ts)
