"""BusinessRepo contract: dedup identity, row merges and the merge policy (05 §3, §4)."""

import uuid

import pytest

from leadatlas.domain import (
    BusinessId,
    InvalidInput,
    JobId,
    LeadFilter,
    NotFound,
    PlaceSource,
    WebsiteKind,
)
from tests.contract.repos.builders import all_leads, later, located, phone, place, upsert
from tests.contract.repos.conftest import Harness
from tests.fakes.factories import make_job_spec


async def test_upsert_create_and_noop(harness: Harness) -> None:
    first = await upsert(harness, located("P1", rating=4.5, categories=("Dentist",)))
    assert first.created
    assert {"ids", "name", "rating", "categories", "address", "location"} <= first.changed_fields
    second = await upsert(harness, located("P1", rating=4.5, categories=("Dentist",)))
    assert not second.created
    assert second.business_id == first.business_id
    assert second.changed_fields == frozenset()


async def test_upsert_without_any_key_raises(harness: Harness) -> None:
    with pytest.raises(InvalidInput):
        await upsert(harness, place(None))


async def test_idless_place_with_fingerprint_dedups(harness: Harness) -> None:
    a = await upsert(harness, located(None))
    b = await upsert(harness, located(None, rating=3.0))
    assert a.business_id == b.business_id
    assert b.changed_fields == {"rating"}


async def test_identity_cid_then_place_id(harness: Harness) -> None:
    a = await upsert(harness, place(None, cid="111"))
    b = await upsert(harness, place("P1", cid="111", at=later(10)))
    c = await upsert(harness, place("P1", at=later(20)))
    assert a.business_id == b.business_id == c.business_id
    assert "ids" in b.changed_fields
    lead = await harness.repos.businesses.get(a.business_id)
    assert lead is not None
    assert lead.place.ids.place_id == "P1"
    assert lead.place.ids.cid == "111"
    assert lead.first_seen_at == later(0)
    assert lead.last_seen_at == later(20)


async def test_identity_place_id_rotation(harness: Harness) -> None:
    a = await upsert(harness, place("OLD", cid="111"))
    b = await upsert(harness, place("NEW", cid="111", at=later(5)))
    assert a.business_id == b.business_id
    c = await upsert(harness, place("OLD", at=later(6)))
    assert c.business_id == a.business_id
    lead = await harness.repos.businesses.get(a.business_id)
    assert lead is not None
    assert lead.place.ids.place_id == "NEW"  # an id already in prior_ids is ignored
    assert len(await all_leads(harness)) == 1


async def test_identity_fingerprint_bridge(harness: Harness) -> None:
    a = await upsert(harness, located(None, cid="111"))
    b = await upsert(harness, located("P1"))
    assert a.business_id == b.business_id  # disjoint id kinds, equal fingerprint
    c = await upsert(harness, located(None, cid="222"))
    assert c.business_id != a.business_id  # same kind, conflicting ids: no bridge
    assert c.created


async def test_identity_row_merge(harness: Harness) -> None:
    a = await upsert(harness, place(None, cid="111", rating=4.0))
    b = await upsert(harness, place("P1", at=later(10), review_count=7))
    job = await harness.repos.jobs.create(make_job_spec(), None)
    await harness.repos.jobs.link_result(job.id, a.business_id, distance_m=5.0, in_area=True)
    await harness.repos.jobs.link_result(job.id, b.business_id, distance_m=9.0, in_area=True)
    c = await upsert(harness, place("P1", cid="111", at=later(20)))
    assert c.business_id == a.business_id  # earliest first_seen_at survives
    assert "ids" in c.changed_fields
    leads = await all_leads(harness)
    assert [lead.business_id for lead in leads] == [a.business_id]
    merged = leads[0]
    assert merged.place.rating == 4.0
    assert merged.place.review_count == 7
    assert merged.first_seen_at == later(0)
    old = await harness.repos.businesses.get(b.business_id)
    assert old is not None
    assert old.business_id == a.business_id
    counts = await harness.repos.jobs.get_counts(job.id)
    assert counts.results_total == 1
    # a later merge re-points, so no chains form
    d = await upsert(harness, place(None, data_id="0x1:0x2", at=later(30)))
    await upsert(harness, place("P1", data_id="0x1:0x2", at=later(40)))
    for gone in (b.business_id, d.business_id):
        lead = await harness.repos.businesses.get(gone)
        assert lead is not None
        assert lead.business_id == a.business_id


async def test_no_duplicate_ids_after_many_upserts(harness: Harness) -> None:
    for i in range(10):
        await upsert(harness, place(f"P{i % 4}", cid=f"{i % 3}", at=later(i)))
    leads = await all_leads(harness)
    for attr in ("place_id", "cid", "data_id"):
        values = [getattr(lead.place.ids, attr) for lead in leads]
        present = [v for v in values if v is not None]
        assert len(present) == len(set(present))


async def test_merge_keeps_values_and_accepts_zero(harness: Harness) -> None:
    full = located(
        "P1",
        rating=4.5,
        review_count=12,
        phone_raw="01712-345678",
        website_url="https://a.example/",
    )
    r = await upsert(harness, full, WebsiteKind.SITE, "a.example", phone())
    sparse = place("P1", at=later(10))
    res = await upsert(harness, sparse)
    assert res.changed_fields == frozenset()
    lead = await harness.repos.businesses.get(r.business_id)
    assert lead is not None
    assert lead.place.rating == 4.5
    assert lead.phone == phone()
    assert lead.website_kind is WebsiteKind.SITE
    assert lead.place.location is not None
    zeros = place("P1", at=later(20), rating=0.0, review_count=0)
    res = await upsert(harness, zeros)
    assert res.changed_fields == {"rating", "review_count"}
    lead = await harness.repos.businesses.get(r.business_id)
    assert lead is not None
    assert (lead.place.rating, lead.place.review_count) == (0.0, 0)


async def test_merge_stale_observation_fills_only(harness: Harness) -> None:
    r = await upsert(harness, place("P1", at=later(100), name="New Name", rating=4.0))
    stale = place(
        "P1",
        at=later(50),
        name="Old Name",
        rating=2.0,
        plus_code="7MMG+2X",
        source=PlaceSource.DETAIL_RPC,
    )
    res = await upsert(harness, stale)
    assert res.changed_fields == {"plus_code"}
    lead = await harness.repos.businesses.get(r.business_id)
    assert lead is not None
    assert (lead.place.name, lead.place.rating) == ("New Name", 4.0)
    assert lead.place.source is PlaceSource.FAST_SEARCH
    assert lead.first_seen_at == later(50)
    assert lead.last_seen_at == later(100)


async def test_website_group_and_phone_rules(harness: Harness) -> None:
    site = place("P1", website_url="https://a.example/")
    r = await upsert(harness, site, WebsiteKind.SITE, "a.example")
    same = place("P1", website_url="https://www.a.example/home", at=later(1))
    assert (await upsert(harness, same, WebsiteKind.SITE, "a.example")).changed_fields == set()
    invalid = place("P1", website_url="not a url", at=later(2))
    assert (await upsert(harness, invalid, WebsiteKind.INVALID)).changed_fields == set()
    other = place("P1", website_url="https://b.example/", at=later(3))
    res = await upsert(harness, other, WebsiteKind.SITE, "b.example")
    assert res.changed_fields == {"website_url"}
    first = await upsert(harness, place("P1", phone_raw="017", at=later(4)), ph=phone())
    assert first.changed_fields == {"phone_raw", "phone"}
    same_phone = place("P1", phone_raw="+880 1712", at=later(5))
    assert (await upsert(harness, same_phone, ph=phone())).changed_fields == set()
    lead = await harness.repos.businesses.get(r.business_id)
    assert lead is not None
    assert lead.place.phone_raw == "017"


async def test_mark_detail_checked(harness: Harness) -> None:
    r = await upsert(harness, place("P1"))
    await harness.repos.businesses.mark_detail_checked(r.business_id, later(5))
    with pytest.raises(NotFound):
        await harness.repos.businesses.mark_detail_checked(BusinessId(uuid.uuid4()), later(5))


async def test_get_unknown_is_none(harness: Harness) -> None:
    assert await harness.repos.businesses.get(BusinessId(uuid.uuid4())) is None
    assert await all_leads(harness, LeadFilter(job_id=JobId(uuid.uuid4()))) == []
