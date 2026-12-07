import uuid

import pytest
from pydantic import ValidationError

from leadatlas.domain import (
    BusinessId,
    DetailResult,
    FetchStatus,
    JobId,
    LeadFilter,
    LeadScore,
    LeadView,
    Page,
    PageDoc,
    PageKind,
    PageRequest,
    ParseResult,
    ScorePart,
    WebsiteKind,
)
from leadatlas.domain.base import FrozenMap
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import (
    make_block,
    make_collect_result,
    make_fetch_result,
    make_place,
    make_query,
)


def test_cell_query_defaults_and_limits() -> None:
    query = make_query()
    assert query.language == "en"
    with pytest.raises(ValidationError):
        make_query(max_results=-1)
    with pytest.raises(ValidationError):
        make_query(country_code="bd")


def test_collect_result_keeps_places_with_block() -> None:
    result = make_collect_result(make_place(), block=make_block())
    assert len(result.places) == 1
    assert result.block is not None
    with pytest.raises(ValidationError):
        make_collect_result(pages_fetched=-1)


def test_detail_and_parse_results() -> None:
    detail = DetailResult(place=make_place(), filled=frozenset({"phone_raw"}), block=None)
    assert detail.filled == {"phone_raw"}
    parsed = ParseResult(places=(), warnings=("w",), fallback_hits={"name": 2})
    assert isinstance(parsed.fallback_hits, FrozenMap)
    assert ParseResult.model_validate_json(parsed.model_dump_json()) == parsed
    with pytest.raises(ValidationError):
        ParseResult(places=(), warnings=(), fallback_hits={"name": -1})


def test_fetch_result_ranges() -> None:
    assert make_fetch_result("https://a.example/").status is FetchStatus.HTTP
    with pytest.raises(ValidationError):
        make_fetch_result("https://a.example/", http_status=99)
    with pytest.raises(ValidationError):
        make_fetch_result("https://a.example/", elapsed_ms=-1)
    doc = PageDoc(url="https://a.example/", html="<p>", is_homepage=True, page_kind=PageKind.HOME)
    assert doc.is_homepage
    assert PageDoc.model_validate({**doc.model_dump(), "page_kind": "contact"}).page_kind is (
        PageKind.CONTACT
    )
    with pytest.raises(ValidationError):
        PageDoc.model_validate({**doc.model_dump(), "page_kind": "blog"})


@pytest.mark.parametrize("total", [0, 100])
def test_lead_score_total_bounds_accepted(total: int) -> None:
    assert LeadScore(total=total, profile="default", parts=()).total == total


@pytest.mark.parametrize("total", [-1, 101])
def test_lead_score_total_bounds_rejected(total: int) -> None:
    with pytest.raises(ValidationError):
        LeadScore(total=total, profile="default", parts=())


def test_lead_view() -> None:
    lead = LeadView(
        business_id=BusinessId(uuid.UUID(int=7)),
        place=make_place(),
        phone=None,
        website_kind=WebsiteKind.NONE,
        website=None,
        distance_m=12.5,
        in_area=True,
        score=LeadScore(
            total=40, profile="default", parts=(ScorePart(name="phone", points=40, reason="r"),)
        ),
        first_seen_at=DEFAULT_START,
        last_seen_at=DEFAULT_START,
    )
    assert LeadView.model_validate_json(lead.model_dump_json()) == lead
    with pytest.raises(ValidationError):
        LeadView.model_validate({**lead.model_dump(), "distance_m": -1.0})


def test_page_request_bounds() -> None:
    assert PageRequest() == PageRequest(limit=50, cursor=None)
    assert PageRequest(limit=1).limit == 1
    assert PageRequest(limit=200).limit == 200
    for bad in (0, 201):
        with pytest.raises(ValidationError):
            PageRequest(limit=bad)


def test_page_is_generic_and_lead_filter_optional() -> None:
    page = Page[int](items=(1, 2), next_cursor="c")
    assert page.items == (1, 2)
    with pytest.raises(ValidationError):
        Page[int].model_validate({"items": ["x"], "next_cursor": None})
    assert LeadFilter().job_id is None
    job_id = JobId(uuid.UUID(int=3))
    assert LeadFilter(job_id=job_id).job_id == job_id


def test_cell_query_saturation_threshold() -> None:
    assert make_query().saturation_threshold == 100
    assert make_query(saturation_threshold=200).saturation_threshold == 200
    for bad in (0, 201):
        with pytest.raises(ValidationError):
            make_query(saturation_threshold=bad)


def test_result_diagnostics_default_empty() -> None:
    result = make_collect_result(fallback_hits={"address.city": 2})
    assert isinstance(result.fallback_hits, FrozenMap)
    assert make_collect_result().fallback_hits == {}
    detail = DetailResult(place=make_place())
    assert (detail.filled, detail.warnings, detail.fallback_hits, detail.block) == (
        frozenset(),
        (),
        {},
        None,
    )
    parsed = ParseResult(places=(), raw_count=20)
    assert parsed.raw_count == 20
    with pytest.raises(ValidationError):
        ParseResult(places=(), raw_count=-1)


def test_fetch_result_headers() -> None:
    result = make_fetch_result("https://a.example/", headers=[("server", "nginx")])
    assert result.headers == (("server", "nginx"),)
    assert make_fetch_result("https://a.example/").headers == ()
