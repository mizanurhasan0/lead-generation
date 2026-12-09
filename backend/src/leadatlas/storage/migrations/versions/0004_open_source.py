"""``open_place.source``: which open dataset a place came from (Overture or OpenStreetMap).

Revision ID: 0004_open_source
Revises: 0003_open_confidence
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_open_source"
down_revision: str | None = "0003_open_confidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Existing rows are Overture places, which is what the default says."""
    op.add_column(
        "open_place",
        sa.Column("source", sa.Text(), server_default="overture", nullable=False),
    )
    op.create_check_constraint("source_known", "open_place", "source IN ('overture', 'osm')")


def downgrade() -> None:
    """OpenStreetMap places have no home in the older schema; they are removed."""
    op.execute("DELETE FROM open_place WHERE source <> 'overture'")
    op.drop_constraint("source_known", "open_place", type_="check")
    op.drop_column("open_place", "source")
