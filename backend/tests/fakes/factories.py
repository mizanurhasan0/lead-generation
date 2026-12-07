"""Builders for valid domain objects with overridable fields, for tests of every module.

Each builder validates through Pydantic, so overrides are checked like real input.
"""

import uuid
from datetime import datetime

from leadatlas.domain import (
    BBox,
    BlockKind,
    BlockSignal,
    Cell,
    CellId,
    CellQuery,
    CollectResult,
    EnrichMode,
    FetchResult,
    FetchStatus,
    GeoArea,
    Job,
    JobId,
    JobSpec,
    JobStage,
    JobStatus,
    Place,
    PlaceSource,
    Progress,
    WebsiteProfile,
)
from tests.fakes.clock import DEFAULT_START

DHAKA_BBOX = {"min_lat": 23.70, "min_lng": 90.35, "max_lat": 23.90, "max_lng": 90.50}


def make_bbox(**overrides: object) -> BBox:
    """Return a small box over Dhaka."""
    return BBox.model_validate({**DHAKA_BBOX, **overrides})


def make_area(**overrides: object) -> GeoArea:
    """Return a resolved area over Dhaka."""
    bbox = make_bbox()
    fields: dict[str, object] = {
        "name": "Dhaka",
        "center": bbox.center(),
        "bbox": bbox,
        "country_code": "BD",
        "source": "literal",
    }
    return GeoArea.model_validate({**fields, **overrides})


def make_cell(cell_id: str = "c0", **overrides: object) -> Cell:
    """Return a depth-0 cell over Dhaka."""
    bbox = make_bbox()
    fields: dict[str, object] = {
        "id": CellId(cell_id),
        "bbox": bbox,
        "center": bbox.center(),
        "zoom": 14,
        "depth": 0,
        "parent_id": None,
    }
    return Cell.model_validate({**fields, **overrides})


def make_query(cell: Cell | None = None, **overrides: object) -> CellQuery:
    """Return a query for ``cell`` (default ``make_cell()``)."""
    fields: dict[str, object] = {
        "keyword": "dentist",
        "cell": cell or make_cell(),
        "country_code": "BD",
        "max_results": None,
    }
    return CellQuery.model_validate({**fields, **overrides})


def make_place(place_id: str | None = "ChIJtest", **overrides: object) -> Place:
    """Return a minimal place: a name, one id and every optional field unknown."""
    fields: dict[str, object] = {
        "ids": {"place_id": place_id, "cid": None, "data_id": None},
        "name": "Acme Dental",
        "primary_category": None,
        "location": None,
        "phone_raw": None,
        "website_url": None,
        "rating": None,
        "review_count": None,
        "price_level": None,
        "hours": None,
        "status_text": None,
        "plus_code": None,
        "timezone": None,
        "description": None,
        "maps_url": None,
        "reservation_url": None,
        "order_url": None,
        "menu_url": None,
        "thumbnail_url": None,
        "source": PlaceSource.FAST_SEARCH,
        "fetched_at": DEFAULT_START,
    }
    return Place.model_validate({**fields, **overrides})


def make_block(
    kind: BlockKind = BlockKind.HTTP_429, target: str = "google.search", **overrides: object
) -> BlockSignal:
    """Return a block signal observed at the default fake start time."""
    fields: dict[str, object] = {
        "kind": kind,
        "target": target,
        "detail": None,
        "observed_at": DEFAULT_START,
    }
    return BlockSignal.model_validate({**fields, **overrides})


def make_collect_result(*places: Place, **overrides: object) -> CollectResult:
    """Return a natural-end result holding ``places``."""
    fields: dict[str, object] = {
        "places": places,
        "saturated": False,
        "pages_fetched": 1,
        "block": None,
        "warnings": (),
    }
    return CollectResult.model_validate({**fields, **overrides})


def make_fetch_result(url: str, html: str = "<html></html>", **overrides: object) -> FetchResult:
    """Return a successful HTTP fetch of ``url``."""
    fields: dict[str, object] = {
        "status": FetchStatus.HTTP,
        "url": url,
        "final_url": url,
        "http_status": 200,
        "content_type": "text/html",
        "html": html,
        "elapsed_ms": 5,
        "error": None,
    }
    return FetchResult.model_validate({**fields, **overrides})


def make_website_profile(domain: str = "acme.example", **overrides: object) -> WebsiteProfile:
    """Return a successfully crawled profile without contacts."""
    fields: dict[str, object] = {
        "domain": domain,
        "start_url": f"https://{domain}/",
        "final_url": f"https://{domain}/",
        "fetch_status": FetchStatus.HTTP,
        "enrich_mode": EnrichMode.KEY_PAGES,
        "pages_crawled": 1,
        "title": None,
        "description": None,
        "contacts": (),
        "tech": None,
        "mismatch": False,
        "email_host": None,
        "error": None,
        "crawled_at": DEFAULT_START,
    }
    return WebsiteProfile.model_validate({**fields, **overrides})


def make_job_spec(**overrides: object) -> JobSpec:
    """Return a one-keyword job over a literal box."""
    fields: dict[str, object] = {
        "name": "Dentists in Dhaka",
        "keywords": ("dentist",),
        "location": {"kind": "bbox", "bbox": DHAKA_BBOX},
    }
    return JobSpec.model_validate({**fields, **overrides})


def make_progress(at: datetime = DEFAULT_START, **overrides: object) -> Progress:
    """Return all-zero progress in the ``QUEUED`` stage."""
    counters = [
        "cells_total",
        "cells_done",
        "cells_blocked",
        "places_found",
        "places_new",
        "details_total",
        "details_done",
        "websites_total",
        "websites_done",
    ]
    fields: dict[str, object] = {"stage": JobStage.QUEUED, "updated_at": at}
    fields.update(dict.fromkeys(counters, 0))
    return Progress.model_validate({**fields, **overrides})


def make_job(**overrides: object) -> Job:
    """Return a ``PENDING`` job built from ``make_job_spec()``."""
    fields: dict[str, object] = {
        "id": JobId(uuid.UUID(int=1)),
        "spec": make_job_spec(),
        "status": JobStatus.PENDING,
        "stop_reason": None,
        "error": None,
        "progress": make_progress(),
        "created_by": None,
        "created_at": DEFAULT_START,
        "started_at": None,
        "finished_at": None,
    }
    return Job.model_validate({**fields, **overrides})
