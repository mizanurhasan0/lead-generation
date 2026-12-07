"""Stored export files and maintenance results (01-contracts.md section 3.8, 07-export-cli.md)."""

from pathlib import PurePosixPath
from typing import Self

from pydantic import Field, model_validator

from leadatlas.domain.base import Counts, DomainModel, NonNegativeInt, Sha256Hex, UtcDatetime
from leadatlas.domain.enums import ExportFormat, ExportProfile, ExportStatus
from leadatlas.domain.ids import ExportId, UserId
from leadatlas.domain.models.query import LeadFilter


class ExportFile(DomainModel):
    """One export request and, once ``READY``, its finished file.

    A ``READY`` export has a row count, size, checksum and path; a ``FAILED`` one has an error.
    ``path`` is relative to the export directory.
    """

    id: ExportId
    status: ExportStatus
    fmt: ExportFormat
    profile: ExportProfile
    filter: LeadFilter
    row_count: NonNegativeInt | None = None
    size_bytes: NonNegativeInt | None = None
    sha256: Sha256Hex | None = None
    path: str | None = Field(default=None, min_length=1)
    error: str | None = None
    created_by: UserId | None = None
    created_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    expires_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _check_status_fields(self) -> Self:
        if self.path is not None:
            parts = PurePosixPath(self.path)
            if parts.is_absolute() or ".." in parts.parts or "\\" in self.path:
                msg = f"export path must be relative and stay inside the export dir: {self.path!r}"
                raise ValueError(msg)
        if self.status is ExportStatus.READY and None in (
            self.row_count,
            self.size_bytes,
            self.sha256,
            self.path,
        ):
            msg = "a ready export needs row_count, size_bytes, sha256 and path"
            raise ValueError(msg)
        if self.status is ExportStatus.FAILED and self.error is None:
            msg = "a failed export needs an error"
            raise ValueError(msg)
        return self


class SweepResult(DomainModel):
    """What one maintenance sweep deleted, and which export files the caller must remove."""

    counts: Counts = Field(default_factory=dict, validate_default=True)
    expired_export_paths: tuple[str, ...] = ()
