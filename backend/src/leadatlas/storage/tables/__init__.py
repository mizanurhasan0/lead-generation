"""Table classes of the Phase 1 schema; ``metadata`` is what the migrations must match."""

from leadatlas.storage.tables.admin import AppSettingRow, ExportFileRow
from leadatlas.storage.tables.base import Base
from leadatlas.storage.tables.business import Business, BusinessMerge
from leadatlas.storage.tables.job import JobCellRow, JobResultRow, JobRow, LeadScoreRow
from leadatlas.storage.tables.open_place import OpenPlaceRow
from leadatlas.storage.tables.ops import (
    BlockEventRow,
    BreakerStateRow,
    CanaryRunRow,
    GeocodeCacheRow,
    ParserDriftRow,
    TaskQueueRow,
    WorkerHeartbeatRow,
)
from leadatlas.storage.tables.website import ContactRow, Website

metadata = Base.metadata

__all__ = [
    "AppSettingRow",
    "Base",
    "BlockEventRow",
    "BreakerStateRow",
    "Business",
    "BusinessMerge",
    "CanaryRunRow",
    "ContactRow",
    "ExportFileRow",
    "GeocodeCacheRow",
    "JobCellRow",
    "JobResultRow",
    "JobRow",
    "LeadScoreRow",
    "OpenPlaceRow",
    "ParserDriftRow",
    "TaskQueueRow",
    "Website",
    "WorkerHeartbeatRow",
    "metadata",
]
