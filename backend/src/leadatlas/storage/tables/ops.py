"""Caches, reliability state and the task queue table (05-storage.md 2.9, 2.12; 06 C1)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from leadatlas.domain.enums import (
    BlockKind,
    BreakerState,
    CanaryMode,
    CanaryOutcome,
    DriftSource,
    FailureCause,
    JobStage,
)
from leadatlas.storage.tables.base import Base, enum_check
from leadatlas.storage.tables.types import (
    EMPTY_ARRAY,
    EMPTY_OBJECT,
    FALSE,
    UUID_PK_DEFAULT,
    ZERO,
    Boolean,
    Float,
    Integer,
    Json,
    Text,
    TextArray,
    Ts,
    Uuid,
)

TASK_STATUSES = ("ready", "running", "done", "dead")


class GeocodeCacheRow(Base):
    """A resolved area per normalised query key (03 owns the key format)."""

    __tablename__ = "geocode_cache"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    center_lat: Mapped[float] = mapped_column(Float)
    center_lng: Mapped[float] = mapped_column(Float)
    min_lat: Mapped[float] = mapped_column(Float)
    min_lng: Mapped[float] = mapped_column(Float)
    max_lat: Mapped[float] = mapped_column(Float)
    max_lng: Mapped[float] = mapped_column(Float)
    country_code: Mapped[str | None] = mapped_column(Text)
    radius_m: Mapped[int | None] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(Ts)


class BreakerStateRow(Base):
    """Persisted ``BreakerRecord`` of one target (06 B3.1)."""

    __tablename__ = "breaker_state"

    target: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    multiplier: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    last_cause: Mapped[str | None] = mapped_column(Text)
    opened_at: Mapped[datetime | None] = mapped_column(Ts)
    open_until: Mapped[datetime | None] = mapped_column(Ts)
    trials_started: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    trials_succeeded: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    last_trial_at: Mapped[datetime | None] = mapped_column(Ts)
    updated_at: Mapped[datetime] = mapped_column(Ts, index=True)

    __table_args__ = (
        enum_check("state", BreakerState),
        enum_check("last_cause", FailureCause),
        CheckConstraint("multiplier >= 1", name="multiplier_range"),
    )


class CanaryRunRow(Base):
    """One canary run (06 B5.4)."""

    __tablename__ = "canary_run"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    mode: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(Ts)
    finished_at: Mapped[datetime | None] = mapped_column(Ts)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(Text)
    reasons: Mapped[list[str]] = mapped_column(TextArray, server_default=EMPTY_ARRAY)
    places: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    fill_rates: Mapped[dict[str, Any]] = mapped_column(Json, server_default=EMPTY_OBJECT)
    fallback_ratios: Mapped[dict[str, Any]] = mapped_column(Json, server_default=EMPTY_OBJECT)
    block_kind: Mapped[str | None] = mapped_column(Text)
    format_changed: Mapped[bool] = mapped_column(Boolean, server_default=FALSE)
    next_due_at: Mapped[datetime] = mapped_column(Ts)

    __table_args__ = (
        enum_check("mode", CanaryMode),
        enum_check("outcome", CanaryOutcome),
        enum_check("block_kind", BlockKind),
        Index("ix_canary_run_mode_started", "mode", text("started_at DESC")),
    )


class ParserDriftRow(Base):
    """One drift sample (06 B5.4, B5.5)."""

    __tablename__ = "parser_drift"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    ref_id: Mapped[str | None] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(Ts, index=True)
    places: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    fill: Mapped[dict[str, Any]] = mapped_column(Json, server_default=EMPTY_OBJECT)
    fallback_hits: Mapped[dict[str, Any]] = mapped_column(Json, server_default=EMPTY_OBJECT)
    warnings: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    format_changed: Mapped[bool] = mapped_column(Boolean, server_default=FALSE)

    __table_args__ = (enum_check("source", DriftSource), enum_check("stage", JobStage))


class BlockEventRow(Base):
    """One observed block; swept after 30 days."""

    __tablename__ = "block_event"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, server_default=UUID_PK_DEFAULT)
    target: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    observed_at: Mapped[datetime] = mapped_column(Ts, index=True)

    __table_args__ = (enum_check("kind", BlockKind),)


class WorkerHeartbeatRow(Base):
    """Last sign of life per worker process."""

    __tablename__ = "worker_heartbeat"

    worker_id: Mapped[str] = mapped_column(Text, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(Ts)
    last_seen_at: Mapped[datetime] = mapped_column(Ts)


class TaskQueueRow(Base):
    """In-house task queue (06 A7.4, C1); used by ``jobs``, schema owned here."""

    __tablename__ = "task_queue"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(Json)
    dedup_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default=ZERO)
    max_attempts: Mapped[int] = mapped_column(Integer)
    run_at: Mapped[datetime] = mapped_column(Ts)
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_until: Mapped[datetime | None] = mapped_column(Ts)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(Ts)
    updated_at: Mapped[datetime] = mapped_column(Ts)
    finished_at: Mapped[datetime | None] = mapped_column(Ts)

    __table_args__ = (
        CheckConstraint(
            "status IN ({})".format(", ".join(f"'{s}'" for s in TASK_STATUSES)), name="status"
        ),
        Index("ix_task_queue_status_run_at", "status", "run_at"),
        Index(
            "uq_task_queue_dedup_ready",
            "dedup_key",
            unique=True,
            postgresql_where=text("status = 'ready'"),
        ),
        Index(
            "uq_task_queue_dedup_running",
            "dedup_key",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )
