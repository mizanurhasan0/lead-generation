"""Mapper round trips and the pure job / website rules not reached through the fakes."""

import uuid

import pytest

from leadatlas.domain import (
    CellStatus,
    ContactKind,
    FetchStatus,
    InvalidInput,
    JobStatus,
    StopReason,
    TruncationReason,
    WebsiteKind,
)
from leadatlas.storage.job_rules import check_finish, check_transition, detail_columns
from leadatlas.storage.mappers.business import (
    business_id_of,
    place_to_record,
    record_to_values,
    row_to_record,
)
from leadatlas.storage.mappers.job import (
    cell_columns,
    row_to_cell_record,
    upgrade_spec,
)
from leadatlas.storage.mappers.lead import WEBSITE_PREFIX, row_to_lead
from leadatlas.storage.mappers.website import (
    contact_to_values,
    row_to_state,
    row_to_stored_contact,
    state_to_values,
)
from leadatlas.storage.records import BUSINESS_COLUMNS
from leadatlas.storage.website_rules import apply_save, freshness_ttl_s, initial_state
from tests.contract.repos.builders import crawl, email
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_cell, make_place


def test_business_record_roundtrip() -> None:
    place = make_place(
        "P1", categories=("A",), hours={"monday": ("9-5",)}, attributes={"g": ("x",)}
    )
    rec = place_to_record(place, None, WebsiteKind.NONE, None)
    values = record_to_values(rec)
    assert "id" not in values
    assert values["categories"] == ["A"]
    assert values["categories_lc"] == ["a"]
    assert values["hours"] == {"monday": ["9-5"]}
    row = {**values, "id": uuid.UUID(int=1)}
    back = row_to_record(row)
    assert back.categories == ("A",)
    assert back.hours == {"monday": ("9-5",)}
    assert business_id_of(back) == uuid.UUID(int=1)
    with pytest.raises(ValueError, match="no id"):
        business_id_of(rec)
    assert set(BUSINESS_COLUMNS) <= set(row)


def test_website_state_and_contact_roundtrip() -> None:
    state = initial_state(crawl(email("a@acme.example")), DEFAULT_START)
    outcome = apply_save(state, {}, crawl(email("A@acme.example")), DEFAULT_START, inserted=True)
    assert outcome is not None
    values = {**state_to_values(outcome.state), "id": uuid.UUID(int=2)}
    assert row_to_state(values).email_count == 1
    contact = outcome.contacts[0]
    assert contact.value == "a@acme.example"
    row = contact_to_values(contact, uuid.UUID(int=2))
    assert row_to_stored_contact(row) == contact
    lead_row = {f"{WEBSITE_PREFIX}{k}": v for k, v in values.items()}
    rec_values = record_to_values(place_to_record(make_place("P"), None, WebsiteKind.SITE, None))
    lead_row.update(
        {
            **rec_values,
            "id": uuid.UUID(int=3),
            "ls_total": 5,
            "ls_parts": [],
            "ls_profile": "default",
        }
    )
    lead_row.update({"jr_distance_m": None, "jr_in_area": None})
    lead = row_to_lead(lead_row, {uuid.UUID(int=2): [contact]})
    assert lead.website is not None
    assert lead.website.contacts[0].kind is ContactKind.EMAIL
    assert lead.score is not None
    assert lead.score.total == 5


def test_freshness_ttl() -> None:
    assert freshness_ttl_s(FetchStatus.NON_HTML, 100, 10) == 100
    assert freshness_ttl_s(FetchStatus.BLOCKED, 100, 10) == 10
    assert freshness_ttl_s(FetchStatus.BLOCKED, 5, 10) == 5


def test_job_rules() -> None:
    assert check_transition(frozenset({JobStatus.RUNNING}), JobStatus.COMPLETED, None, "x") == (
        None,
        None,
    )
    assert check_transition(
        frozenset({JobStatus.RUNNING}), JobStatus.PARTIAL, StopReason.BLOCKED, None
    ) == (StopReason.BLOCKED, None)
    with pytest.raises(InvalidInput):
        check_transition(frozenset(), JobStatus.RUNNING, None, None)
    with pytest.raises(InvalidInput):
        check_transition(frozenset({JobStatus.RUNNING}), JobStatus.FAILED, None, "  ")
    with pytest.raises(InvalidInput):
        check_transition(
            frozenset({JobStatus.PENDING, JobStatus.COMPLETED}), JobStatus.FAILED, None, "x"
        )
    check_finish(CellStatus.DONE, TruncationReason.MAX_CELLS)
    assert detail_columns({"location", "hours"}) == ("hours", "lat")
    assert detail_columns(set()) == ()


def test_job_mappers() -> None:
    cells = [make_cell("a"), make_cell("b", depth=1, parent_id="a")]
    cols = cell_columns(cells)
    assert cols["parents"] == [None, "a"]
    row = {
        "keyword": "k",
        "cell_id": "b",
        "parent_cell_id": "a",
        "depth": 1,
        "zoom": 14,
        "min_lat": cells[1].bbox.min_lat,
        "min_lng": cells[1].bbox.min_lng,
        "max_lat": cells[1].bbox.max_lat,
        "max_lng": cells[1].bbox.max_lng,
        "center_lat": cells[1].center.lat,
        "center_lng": cells[1].center.lng,
        "status": "done",
        "attempts": 1,
        "found": 2,
        "new_count": 1,
        "truncated_reason": "max_depth",
        "claimed_at": None,
        "finished_at": None,
    }
    record = row_to_cell_record(row)
    assert record.cell == cells[1]
    assert record.truncated_reason is TruncationReason.MAX_DEPTH
    assert upgrade_spec({"name": "x"}, 1) == {"name": "x"}
    with pytest.raises(ValueError, match="spec_version"):
        upgrade_spec({}, 99)
