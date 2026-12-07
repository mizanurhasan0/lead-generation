"""The lead query builder compiles every filter and sort to PostgreSQL with bind parameters only."""

import uuid

import pytest

from leadatlas.domain import JobId, LeadFilter, LeadSort
from leadatlas.storage.cursor import KeyValue, Position
from leadatlas.storage.lead_query import (
    count_statement,
    escape_like,
    page_statement,
)
from tests.contract.repos.test_lead_reads import FILTER_CASES
from tests.fakes.clock import DEFAULT_START
from tests.unit.storage.scripted import DIALECT

JOB = JobId(uuid.UUID(int=1))
KEYS: dict[LeadSort, KeyValue] = {
    LeadSort.LAST_SEEN: DEFAULT_START,
    LeadSort.SCORE: 5,
    LeadSort.DISTANCE: float("inf"),
    LeadSort.RATING: -1.0,
    LeadSort.REVIEW_COUNT: 3,
    LeadSort.NAME: "acme",
}


def sql(stmt: object) -> str:
    return str(stmt.compile(dialect=DIALECT))  # type: ignore[attr-defined]


@pytest.mark.parametrize(("fields", "expected"), FILTER_CASES)
def test_every_filter_compiles(fields: dict[str, object], expected: set[str]) -> None:
    del expected
    flt = LeadFilter.model_validate(fields)
    text = sql(page_statement(flt, None, 10))
    assert "WHERE" in text
    assert "'dhaka'" not in text.lower()  # values are bound, never inlined
    assert "LIMIT" in sql(count_statement(flt, 100))


@pytest.mark.parametrize("sort", list(LeadSort))
@pytest.mark.parametrize("descending", [True, False])
def test_sorts_and_keyset(sort: LeadSort, descending: bool) -> None:
    flt = LeadFilter(job_id=JOB, sort=sort, descending=descending, in_area=True, min_score=10)
    text = sql(page_statement(flt, Position(KEYS[sort], uuid.UUID(int=2)), 50))
    assert ("<" if descending else ">") + " (" in text
    assert "JOIN job_result" in text
    assert ("DESC" in text) is descending


def _one_line(stmt: object) -> str:
    return " ".join(sql(stmt).split())


LINKED = "FROM job_result WHERE job_result.business_id = business.id"


@pytest.mark.parametrize(
    ("in_area", "exists_count"),
    [(True, 1), (False, 2)],
)
def test_in_area_without_a_job_is_a_correlated_exists(in_area: bool, exists_count: int) -> None:
    """W2-3: no join to ``job_result``; one correlated ``EXISTS`` per linked-job condition."""
    flt = LeadFilter(in_area=in_area)
    for stmt in (page_statement(flt, None, 10), count_statement(flt, 10)):
        text = _one_line(stmt)
        assert "JOIN job_result" not in text
        assert text.count("EXISTS (SELECT") == exists_count
        assert text.count(LINKED) == exists_count
    assert "job_result.in_area IS true" in text
    if not in_area:
        # Out of area: linked at least once, and in area for no job.
        assert ") AND NOT (EXISTS (SELECT" in text


@pytest.mark.parametrize("in_area", [True, False])
def test_in_area_with_a_job_reads_the_joined_result(in_area: bool) -> None:
    """With a job the rule is unchanged: the joined ``job_result`` row, no subquery."""
    text = _one_line(page_statement(LeadFilter(job_id=JOB, in_area=in_area), None, 10))
    assert "JOIN job_result" in text
    assert f"job_result.in_area IS {str(in_area).lower()}" in text
    assert "EXISTS" not in text


def test_escape_like() -> None:
    assert escape_like("50%_A\\b") == "50\\%\\_a\\\\b"
