"""Tables ``export_file`` and ``app_setting`` (05-storage.md 2.10, Phase 1 subset).

``created_by`` / ``updated_by`` carry no foreign key yet: ``app_user`` arrives with 08 (Phase 2),
whose migration adds the constraints.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Index
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.domain.enums import ExportFormat, ExportProfile, ExportStatus
from leadatlas.storage.tables.base import Base, enum_check
from leadatlas.storage.tables.types import UUID_PK_DEFAULT, Json, Text, Ts, Uuid


class ExportFileRow(Base):
    """One export request and its finished file (07-CR1)."""

    __tablename__ = "export_file"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    format: Mapped[str] = mapped_column(Text)
    profile: Mapped[str] = mapped_column(Text)
    filter: Mapped[dict[str, Any]] = mapped_column(Json)
    status: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(Text)
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    path: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Ts)
    finished_at: Mapped[datetime | None] = mapped_column(Ts)
    expires_at: Mapped[datetime | None] = mapped_column(Ts)

    __table_args__ = (
        enum_check("format", ExportFormat),
        enum_check("profile", ExportProfile),
        enum_check("status", ExportStatus),
        Index("ix_export_file_created", "created_at", "id"),
    )


class AppSettingRow(Base):
    """A non-secret setting edited in the UI, e.g. the custom scoring profiles."""

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(Json)
    updated_at: Mapped[datetime] = mapped_column(Ts)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
