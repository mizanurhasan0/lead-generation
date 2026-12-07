"""``open_place``: unknown confidence is NULL, and ``name_key`` keeps combining marks.

Revision ID: 0003_open_confidence
Revises: 0002_open_place
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_open_confidence"
down_revision: str | None = "0002_open_place"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME_KEY_SQL = (
    r"""regexp_replace(lower(name), '[\s!"$%&''()*,./:;<=>?@\[\\\]^_`{|}~"""
    r"""\u00b7\u0964\u0965\u2013\u2014\u2018\u2019\u201c\u201d\u2026-]+', '', 'g')"""
)
OLD_NAME_KEY_SQL = "regexp_replace(lower(name), '[[:space:][:punct:]]+', '', 'g')"


def _rebuild_name_key(expression: str) -> None:
    """A generated column's expression cannot be altered in place."""
    op.drop_index("ix_open_place_name_key", "open_place")
    op.drop_column("open_place", "name_key")
    computed = sa.Computed(expression, persisted=True)
    op.add_column("open_place", sa.Column("name_key", sa.Text(), computed, nullable=False))
    op.create_index("ix_open_place_name_key", "open_place", ["name_key"])


def upgrade() -> None:
    """Allow NULL. Rows already stored as 0 stay 0 until their area is imported again."""
    op.alter_column(
        "open_place", "confidence", existing_type=postgresql.DOUBLE_PRECISION(), nullable=True
    )
    _rebuild_name_key(NAME_KEY_SQL)


def downgrade() -> None:
    """Back to NOT NULL; unknown becomes 0, which is what the older code stored."""
    _rebuild_name_key(OLD_NAME_KEY_SQL)
    op.execute("UPDATE open_place SET confidence = 0 WHERE confidence IS NULL")
    op.alter_column(
        "open_place", "confidence", existing_type=postgresql.DOUBLE_PRECISION(), nullable=False
    )
