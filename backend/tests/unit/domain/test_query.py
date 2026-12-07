import uuid

import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    BusinessId,
    JobId,
    LeadFilter,
    LeadSort,
    Page,
    PageRequest,
    WebsiteKind,
)
from tests.fakes.factories import make_bbox

JOB = JobId(uuid.UUID(int=9))


def test_lead_filter_defaults() -> None:
    flt = LeadFilter()
    assert flt.sort is LeadSort.LAST_SEEN
    assert flt.descending is None
    assert flt.job_id is None


def test_lead_filter_job_scope_rules() -> None:
    """``in_area`` needs no job (it then spans every linked job, W2-3); distance still needs one."""
    assert LeadFilter(job_id=JOB, in_area=True, sort=LeadSort.DISTANCE).in_area is True
    assert LeadFilter(in_area=True).in_area is True
    assert LeadFilter(in_area=False).in_area is False
    with pytest.raises(ValidationError, match="distance"):
        LeadFilter(sort=LeadSort.DISTANCE)
    with pytest.raises(ValidationError, match="distance"):
        LeadFilter(in_area=True, sort=LeadSort.DISTANCE)


def test_lead_filter_value_limits() -> None:
    assert LeadFilter(q="  ab  ").q == "ab"
    site_only = frozenset({WebsiteKind.SITE})
    assert LeadFilter(website_kind=site_only).website_kind == site_only
    ids = frozenset({BusinessId(uuid.UUID(int=1))})
    assert LeadFilter(business_ids=ids).business_ids == ids
    assert LeadFilter(bbox=make_bbox(), min_rating=5.0, min_score=100).min_score == 100


@pytest.mark.parametrize(
    "fields",
    [
        {"q": " a "},
        {"q": "x" * 101},
        {"country": "bd"},
        {"city": ""},
        {"website_kind": []},
        {"pixels": []},
        {"cms": []},
        {"phone_line_type": []},
        {"business_ids": []},
        {"business_ids": [str(uuid.UUID(int=i)) for i in range(1001)]},
        {"min_rating": 5.1},
        {"min_reviews": -1},
        {"min_score": 101},
        {"seen_after": "2026-01-01T00:00:00"},
    ],
)
def test_lead_filter_rejects(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LeadFilter.model_validate(fields)


def test_lead_filter_json_round_trip() -> None:
    flt = LeadFilter(job_id=JOB, website_kind=frozenset({WebsiteKind.SITE}), descending=True)
    assert LeadFilter.model_validate_json(flt.model_dump_json()) == flt


def test_page_request_with_total() -> None:
    assert PageRequest().with_total is False
    assert PageRequest(with_total=True, cursor=None).with_total


def test_page_total_rules() -> None:
    page = Page[int](items=(1,), total=10_000, total_is_lower_bound=True)
    assert page.next_cursor is None
    assert Page[int](items=()).total is None
    with pytest.raises(ValidationError, match="lower_bound"):
        Page[int](items=(), total_is_lower_bound=True)
    with pytest.raises(ValidationError):
        Page[int](items=(), total=-1)
