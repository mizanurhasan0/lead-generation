"""Read-side job state: counters taken from rows and single cell records (01-contracts.md §3.6)."""

from collections.abc import Mapping
from typing import Annotated, Self

from pydantic import Field, model_validator

from leadatlas.domain.base import (
    FREEZE_MAPPING,
    MAPPING_AS_DICT,
    Counts,
    DomainModel,
    NonNegativeInt,
    UtcDatetime,
)
from leadatlas.domain.enums import CellStatus, TruncationReason
from leadatlas.domain.models.geo import Cell

CellStatusCounts = Annotated[Mapping[CellStatus, NonNegativeInt], FREEZE_MAPPING, MAPPING_AS_DICT]
"""Cell status mapped to how many cells have it; a missing status counts 0."""


class JobCounts(DomainModel):
    """Counters read from the job's rows; used on (re)start, for the budget and at finish."""

    cells: CellStatusCounts = Field(default_factory=dict, validate_default=True)
    cells_by_keyword: Counts = Field(
        default_factory=dict,
        validate_default=True,
        description="cell rows ever created per keyword, split parents included",
    )
    cells_truncated: NonNegativeInt = 0
    results_total: NonNegativeInt = 0
    results_in_area: NonNegativeInt = 0
    results_new: NonNegativeInt = 0

    def cell_count(self, status: CellStatus) -> int:
        """Return how many cells have ``status`` (0 when none)."""
        return self.cells.get(status, 0)


class CellRecord(DomainModel):
    """One stored cell of a job for one keyword.

    ``truncated_reason`` may only be set on a ``DONE`` cell.
    """

    keyword: str
    cell: Cell
    status: CellStatus
    attempts: NonNegativeInt = 0
    found: NonNegativeInt = 0
    new: NonNegativeInt = 0
    truncated_reason: TruncationReason | None = None
    claimed_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _check_truncation(self) -> Self:
        if self.truncated_reason is not None and self.status is not CellStatus.DONE:
            msg = f"only a done cell can be truncated (got {self.status})"
            raise ValueError(msg)
        return self
