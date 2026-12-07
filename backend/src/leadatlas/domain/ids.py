"""Identifier types. Distinct ``NewType`` wrappers keep ids of different entities apart."""

import uuid
from typing import NewType

BusinessId = NewType("BusinessId", uuid.UUID)
WebsiteId = NewType("WebsiteId", uuid.UUID)
JobId = NewType("JobId", uuid.UUID)
ContactId = NewType("ContactId", uuid.UUID)
CampaignId = NewType("CampaignId", uuid.UUID)
UserId = NewType("UserId", uuid.UUID)
ExportId = NewType("ExportId", uuid.UUID)
CellId = NewType("CellId", str)
"""Deterministic cell identifier; its format is defined in 03-coverage-scoring.md."""
