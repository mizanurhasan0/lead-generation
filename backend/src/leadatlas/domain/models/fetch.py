"""Fetched pages (01-contracts.md section 3.5)."""

from pydantic import Field

from leadatlas.domain.base import DomainModel
from leadatlas.domain.enums import FetchStatus, PageKind

MIN_HTTP_STATUS = 100
MAX_HTTP_STATUS = 599


class FetchResult(DomainModel):
    """Outcome of fetching or rendering one URL; failures are values, not exceptions."""

    status: FetchStatus
    url: str
    final_url: str | None = None
    http_status: int | None = Field(default=None, ge=MIN_HTTP_STATUS, le=MAX_HTTP_STATUS)
    content_type: str | None = None
    headers: tuple[tuple[str, str], ...] = Field(
        default=(), description="allow-listed response headers, lower-case names"
    )
    html: str | None = None
    elapsed_ms: int = Field(ge=0)
    error: str | None = Field(default=None, description='short prefixed text, e.g. "dns: …"')


class PageDoc(DomainModel):
    """One fetched page handed to the extractors."""

    url: str
    html: str
    is_homepage: bool
    page_kind: PageKind
