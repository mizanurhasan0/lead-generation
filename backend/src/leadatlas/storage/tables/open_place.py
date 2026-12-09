"""Table ``open_place``: places from open datasets, replaced per area on every import."""

from datetime import datetime

from sqlalchemy import CheckConstraint, Computed, Index
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.storage.tables.base import Base
from leadatlas.storage.tables.types import Float, Text, Ts

NAME_KEY_SQL = (
    r"""regexp_replace(lower(name), '[\s!"$%&''()*,./:;<=>?@\[\\\]^_`{|}~"""
    r"""\u00b7\u0964\u0965\u2013\u2014\u2018\u2019\u201c\u201d\u2026-]+', '', 'g')"""
)
"""Loose name identity; the lead board applies the same expression to ``business.name``.

The punctuation is listed, not ``[:punct:]``: that class also removes the Bangla virama and nukta
(two different names would become one) and the ``+`` and ``#`` of "C++" or "A+"."""


class OpenPlaceRow(Base):
    """One open-data place of one imported area."""

    __tablename__ = "open_place"

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text, server_default="overture")
    area: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    category_path: Mapped[str | None] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    phone_e164: Mapped[str | None] = mapped_column(Text)
    phone_line_type: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    website_url: Mapped[str | None] = mapped_column(Text)
    social_url: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    imported_at: Mapped[datetime] = mapped_column(Ts)
    name_key: Mapped[str] = mapped_column(Text, Computed(NAME_KEY_SQL, persisted=True))

    __table_args__ = (
        CheckConstraint("name <> ''", name="name_not_empty"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        CheckConstraint("source IN ('overture', 'osm')", name="source_known"),
        Index("ix_open_place_area", "area"),
        Index("ix_open_place_phone_e164", "phone_e164"),
        Index("ix_open_place_name_key", "name_key"),
    )
