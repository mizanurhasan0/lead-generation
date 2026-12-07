"""Tables ``website`` and ``contact`` (05-storage.md 2.3, 2.4)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.domain.enums import (
    Cms,
    ContactFlag,
    ContactKind,
    EmailHost,
    EnrichMode,
    FetchStatus,
    Pixel,
    SocialPlatform,
)
from leadatlas.storage.tables.base import Base, enum_array_check, enum_check, lower_check
from leadatlas.storage.tables.types import (
    EMPTY_ARRAY,
    FALSE,
    UUID_PK_DEFAULT,
    ZERO,
    Boolean,
    Float,
    Integer,
    Text,
    TextArray,
    Ts,
    Uuid,
)

MAIL_DOMAIN_SQL = "CASE WHEN kind = 'email' THEN split_part(value, '@', 2) END"


class Website(Base):
    """One crawled registrable domain: latest attempt plus the last replacing snapshot."""

    __tablename__ = "website"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    domain: Mapped[str] = mapped_column(Text)
    start_url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    fetch_status: Mapped[str] = mapped_column(Text)
    enrich_mode: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    mismatch: Mapped[bool] = mapped_column(Boolean, server_default=FALSE)
    crawled_at: Mapped[datetime] = mapped_column(Ts)
    last_success_at: Mapped[datetime | None] = mapped_column(Ts)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    pages_crawled: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    cms: Mapped[str | None] = mapped_column(Text)
    pixels: Mapped[list[str] | None] = mapped_column(TextArray)
    mobile_friendly: Mapped[bool | None] = mapped_column(Boolean)
    https: Mapped[bool | None] = mapped_column(Boolean)
    email_host: Mapped[str | None] = mapped_column(Text)
    email_count: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    verified_email_count: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    phone_count: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    social_count: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    created_at: Mapped[datetime] = mapped_column(Ts)
    updated_at: Mapped[datetime] = mapped_column(Ts)

    __table_args__ = (
        UniqueConstraint("domain", name="uq_website_domain"),
        lower_check("domain"),
        CheckConstraint("domain NOT LIKE 'www.%'", name="domain_no_www"),
        CheckConstraint("pages_crawled >= 0", name="pages_crawled_range"),
        enum_check("fetch_status", FetchStatus),
        enum_check("enrich_mode", EnrichMode, exclude=(EnrichMode.OFF,)),
        enum_check("cms", Cms),
        enum_check("email_host", EmailHost),
        enum_array_check("pixels", Pixel),
        Index("ix_website_has_email", "domain", postgresql_where=text("email_count > 0")),
        Index("ix_website_pixels", "pixels", postgresql_using="gin"),
    )


class ContactRow(Base):
    """One email, phone or social profile of a website; retired rows are kept until swept."""

    __tablename__ = "contact"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    website_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("website.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(Text)
    mail_domain: Mapped[str | None] = mapped_column(Text, Computed(MAIL_DOMAIN_SQL, persisted=True))
    sources: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    confidence: Mapped[float] = mapped_column(Float)
    is_official: Mapped[bool] = mapped_column(Boolean, server_default=FALSE)
    flags: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    first_seen_at: Mapped[datetime] = mapped_column(Ts)
    last_seen_at: Mapped[datetime] = mapped_column(Ts)
    retired_at: Mapped[datetime | None] = mapped_column(Ts)

    __table_args__ = (
        UniqueConstraint("website_id", "kind", "value", name="uq_contact_website_kind_value"),
        enum_check("kind", ContactKind),
        enum_check("platform", SocialPlatform),
        enum_array_check("flags", ContactFlag),
        CheckConstraint("kind <> 'email' OR value = lower(value)", name="email_lower"),
        CheckConstraint("(kind = 'social') = (platform IS NOT NULL)", name="platform_iff_social"),
        CheckConstraint("cardinality(sources) <= 10", name="sources_max"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        Index("ix_contact_mail_domain", "mail_domain", postgresql_where=text("kind = 'email'")),
    )
