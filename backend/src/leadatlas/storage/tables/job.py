"""Tables ``job``, ``job_cell``, ``job_result`` and ``lead_score`` (05-storage.md 2.5-2.8)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, SmallInteger, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.domain.enums import CellStatus, JobStage, JobStatus, StopReason, TruncationReason
from leadatlas.storage.tables.base import Base, enum_check
from leadatlas.storage.tables.types import (
    FALSE,
    UUID_PK_DEFAULT,
    ZERO,
    Boolean,
    Float,
    Integer,
    Json,
    Text,
    Ts,
    Uuid,
)

FINAL_STATUSES_SQL = "status IN ('completed', 'partial', 'failed', 'cancelled')"


class JobRow(Base):
    """One job: copied spec name, status, progress, area and the cell ordinal allocator."""

    __tablename__ = "job"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    stage: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    stop_reason: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, server_default=FALSE)
    spec: Mapped[dict[str, Any]] = mapped_column(Json)
    spec_version: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    progress: Mapped[dict[str, Any]] = mapped_column(Json)
    progress_updated_at: Mapped[datetime] = mapped_column(Ts)
    area: Mapped[dict[str, Any] | None] = mapped_column(Json)
    next_ordinal: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(Ts)
    started_at: Mapped[datetime | None] = mapped_column(Ts)
    finished_at: Mapped[datetime | None] = mapped_column(Ts)

    __table_args__ = (
        enum_check("status", JobStatus),
        enum_check("stage", JobStage),
        enum_check("stop_reason", StopReason),
        CheckConstraint(
            "(stop_reason IS NOT NULL) = (status IN ('partial', 'cancelled'))",
            name="stop_reason_iff",
        ),
        CheckConstraint("(error IS NOT NULL) = (status = 'failed')", name="error_iff"),
        CheckConstraint(
            f"(finished_at IS NOT NULL) = ({FINAL_STATUSES_SQL})", name="finished_at_iff"
        ),
        Index("ix_job_created", "created_at", "id"),
        Index(
            "ix_job_unfinished",
            "created_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
    )


class JobCellRow(Base):
    """One search cell of a job for one keyword, with its geometry and planner ordinal."""

    __tablename__ = "job_cell"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("job.id", ondelete="CASCADE"))
    keyword: Mapped[str] = mapped_column(Text)
    cell_id: Mapped[str] = mapped_column(Text)
    parent_cell_id: Mapped[str | None] = mapped_column(Text)
    depth: Mapped[int] = mapped_column(Integer)
    zoom: Mapped[int] = mapped_column(Integer)
    min_lat: Mapped[float] = mapped_column(Float)
    min_lng: Mapped[float] = mapped_column(Float)
    max_lat: Mapped[float] = mapped_column(Float)
    max_lng: Mapped[float] = mapped_column(Float)
    center_lat: Mapped[float] = mapped_column(Float)
    center_lng: Mapped[float] = mapped_column(Float)
    ordinal: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    found: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    new_count: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    truncated_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Ts)
    claimed_at: Mapped[datetime | None] = mapped_column(Ts)
    finished_at: Mapped[datetime | None] = mapped_column(Ts)

    __table_args__ = (
        UniqueConstraint("job_id", "keyword", "cell_id", name="uq_job_cell_job_keyword_cell"),
        CheckConstraint("depth >= 0", name="depth_range"),
        CheckConstraint("zoom BETWEEN 1 AND 21", name="zoom_range"),
        enum_check("status", CellStatus),
        enum_check("truncated_reason", TruncationReason),
        Index(
            "ix_job_cell_claim",
            "job_id",
            "depth",
            "ordinal",
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_job_cell_job_status", "job_id", "status"),
    )


class JobResultRow(Base):
    """Membership of a business in a job, with its distance from the job's centre."""

    __tablename__ = "job_result"

    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("job.id", ondelete="CASCADE"), primary_key=True
    )
    business_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("business.id", ondelete="CASCADE"), primary_key=True
    )
    distance_m: Mapped[float | None] = mapped_column(Float)
    in_area: Mapped[bool] = mapped_column(Boolean)
    linked_at: Mapped[datetime] = mapped_column(Ts)

    __table_args__ = (
        CheckConstraint("distance_m >= 0", name="distance_range"),
        Index("ix_job_result_distance", "job_id", "distance_m", "business_id"),
        Index("ix_job_result_business", "business_id"),
    )


class LeadScoreRow(Base):
    """The latest score of a business under one profile."""

    __tablename__ = "lead_score"

    business_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("business.id", ondelete="CASCADE"), primary_key=True
    )
    profile: Mapped[str] = mapped_column(Text, primary_key=True)
    total: Mapped[int] = mapped_column(SmallInteger)
    parts: Mapped[list[dict[str, Any]]] = mapped_column(Json)
    scored_at: Mapped[datetime] = mapped_column(Ts)

    __table_args__ = (
        CheckConstraint("total BETWEEN 0 AND 100", name="total_range"),
        Index("ix_lead_score_profile_total", "profile", "total", "business_id"),
    )
