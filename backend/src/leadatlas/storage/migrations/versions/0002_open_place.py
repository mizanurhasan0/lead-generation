"""Open-data places (a second lead source). Additive: no existing table changes.

Revision ID: 0002_open_place
Revises: 0001_initial
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_open_place"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME_KEY_SQL = "regexp_replace(lower(name), '[[:space:][:punct:]]+', '', 'g')"


def _text(name: str, *, nullable: bool = True) -> sa.Column[str]:
    return sa.Column(name, sa.Text(), nullable=nullable)


def _float(name: str) -> sa.Column[float]:
    return sa.Column(name, postgresql.DOUBLE_PRECISION(), nullable=False)


def upgrade() -> None:
    """Create ``open_place`` and its indexes."""
    op.create_table(
        "open_place",
        _text("source_id", nullable=False),
        _text("area", nullable=False),
        _text("name", nullable=False),
        _text("category"),
        _text("category_path"),
        _text("address"),
        _float("lat"),
        _float("lng"),
        _text("phone_e164"),
        _text("phone_line_type"),
        _text("email"),
        _text("website_url"),
        _text("social_url"),
        _float("confidence"),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("name_key", sa.Text(), sa.Computed(NAME_KEY_SQL, persisted=True), nullable=False),
        sa.CheckConstraint("name <> ''", name=op.f("ck_open_place_name_not_empty")),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name=op.f("ck_open_place_confidence_range")
        ),
        sa.PrimaryKeyConstraint("source_id", name=op.f("pk_open_place")),
    )
    op.create_index("ix_open_place_area", "open_place", ["area"])
    op.create_index("ix_open_place_phone_e164", "open_place", ["phone_e164"])
    op.create_index("ix_open_place_name_key", "open_place", ["name_key"])


def downgrade() -> None:
    """Drop the table; collected leads are untouched."""
    op.drop_table("open_place")
