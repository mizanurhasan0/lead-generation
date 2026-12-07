"""``PgBusinessRepo`` and ``LeadReader`` control flow on a scripted connection (no server)."""

import uuid
from typing import Any

import pytest

from leadatlas.domain import (
    BusinessId,
    InvalidInput,
    LeadFilter,
    LeadSort,
    NotFound,
    PageRequest,
    WebsiteKind,
)
from leadatlas.storage.business_repo import PgBusinessRepo
from leadatlas.storage.db import QueryTimeoutError
from leadatlas.storage.lead_read import LeadReader
from leadatlas.storage.mappers.business import place_to_record, record_to_values
from leadatlas.storage.mappers.website import state_to_values
from leadatlas.storage.website_rules import initial_state
from tests.contract.repos.builders import crawl, later
from tests.fakes import FakeClock
from tests.fakes.factories import make_place
from tests.unit.storage.scripted import Result, ScriptedConn, ScriptedDatabase, when

KEY = b"k" * 32


def business_row(place_id: str | None, n: int, **fields: object) -> dict[str, Any]:
    ids = {"place_id": place_id, "cid": fields.pop("cid", None), "data_id": None}
    rec = place_to_record(make_place(place_id, ids=ids, **fields), None, WebsiteKind.NONE, None)
    return {**record_to_values(rec), "id": uuid.UUID(int=n)}


def lead_row(n: int, *, site: bool = False) -> dict[str, Any]:
    row = business_row(f"P{n}", n)
    state = state_to_values(initial_state(crawl(), later(0)))
    row.update({f"w_{k}": (v if site else None) for k, v in state.items()})
    row["w_id"] = uuid.UUID(int=100 + n) if site else None
    row.update(
        {"ls_total": None, "ls_parts": None, "ls_profile": None, "jr_distance_m": None,
         "jr_in_area": None, "sort_key": row["last_seen_at"]}
    )  # fmt: skip
    return row


def repo(conn: ScriptedConn) -> tuple[PgBusinessRepo, ScriptedDatabase]:
    db = ScriptedDatabase(conn)
    reader = LeadReader(db, KEY, count_cap=10, chunk_rows=2)
    return PgBusinessRepo(db, reader, FakeClock()), db


async def test_upsert_insert_path() -> None:
    new_id = uuid.UUID(int=5)
    conn = ScriptedConn(when(("INSERT INTO business", Result([{"id": new_id}]))))
    businesses, db = repo(conn)
    result = await businesses.upsert(make_place("P1"), None, WebsiteKind.NONE)
    assert (result.business_id, result.created) == (new_id, True)
    assert db.calls[-1]["retry_unique"] is True
    assert conn.executed[0].startswith("SELECT pg_advisory_xact_lock")
    assert "FOR UPDATE" in conn.executed[1]
    with pytest.raises(InvalidInput):
        await businesses.upsert(make_place(None), None, WebsiteKind.NONE)


async def test_upsert_update_and_merge_paths() -> None:
    survivor = business_row(None, 1, cid="111", rating=4.0)
    other = business_row("P1", 2, fetched_at=later(5))
    conn = ScriptedConn(when(("FROM business", Result([survivor, other]))))
    businesses, _ = repo(conn)
    place = make_place(
        "P1", ids={"place_id": "P1", "cid": "111", "data_id": None}, fetched_at=later(9)
    )
    result = await businesses.upsert(place, None, WebsiteKind.NONE)
    assert result.business_id == uuid.UUID(int=1)
    assert "ids" in result.changed_fields
    joined = "\n".join(conn.executed)
    assert "INSERT INTO job_result" in joined
    assert "INSERT INTO business_merge" in joined
    assert joined.index("DELETE FROM business") < joined.index("UPDATE business SET")
    single = ScriptedConn(when(("FROM business", Result([business_row("P1", 3)]))))
    businesses, _ = repo(single)
    again = await businesses.upsert(make_place("P1"), None, WebsiteKind.NONE)
    assert (again.created, again.changed_fields) == (False, frozenset())


async def test_get_search_and_cursor() -> None:
    rows = [lead_row(1, site=True), lead_row(2), lead_row(3)]
    contact: dict[str, Any] = {
        "kind": "email", "value": "a@acme.example", "platform": None, "sources": [],
        "confidence": 0.5, "is_official": False, "flags": [], "first_seen_at": later(0),
        "last_seen_at": later(0), "retired_at": None, "website_id": uuid.UUID(int=101),
    }  # fmt: skip
    conn = ScriptedConn(
        when(
            ("FROM contact", Result([contact])),
            ("count(*)", Result([{"n": 50}])),
            ("business_merge", Result([{"v": uuid.UUID(int=1)}])),
            ("FROM business", Result(rows)),
        )
    )
    businesses, _ = repo(conn)
    page = await businesses.search(LeadFilter(), PageRequest(limit=2, with_total=True))
    assert [lead.business_id for lead in page.items] == [uuid.UUID(int=1), uuid.UUID(int=2)]
    assert page.items[0].website is not None
    assert page.items[0].website.contacts[0].value == "a@acme.example"
    assert (page.total, page.total_is_lower_bound) == (10, True)
    assert page.next_cursor is not None
    await businesses.search(LeadFilter(), PageRequest(limit=2, cursor=page.next_cursor))
    assert "(business.last_seen_at, business.id) < (" in conn.executed[-2]
    lead = await businesses.get(BusinessId(uuid.UUID(int=1)))
    assert lead is not None
    streamed = [x.business_id async for x in businesses.stream(LeadFilter(sort=LeadSort.NAME))]
    assert len(streamed) == 3


async def test_count_timeout_and_mark_detail() -> None:
    def respond(sql: str, params: object) -> Result | None:
        del params
        if "count(*)" in sql:
            raise QueryTimeoutError("statement timeout")
        if sql.startswith("UPDATE business"):
            return Result(rowcount=0)
        return None

    businesses, _ = repo(ScriptedConn(respond))
    page = await businesses.search(LeadFilter(), PageRequest(with_total=True))
    assert page.total is None
    with pytest.raises(NotFound):
        await businesses.mark_detail_checked(BusinessId(uuid.uuid4()), later(1))
    assert (
        await repo(ScriptedConn(when(("business_merge", Result([{"v": uuid.UUID(int=4)}])))))[
            0
        ].get(BusinessId(uuid.UUID(int=4)))
        is None
    )
