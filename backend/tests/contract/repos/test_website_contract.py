"""WebsiteRepo contract: replacing vs status-only saves, retire-not-delete, freshness (05 §5)."""

import pytest

from leadatlas.domain import (
    Cms,
    ContactFlag,
    EnrichMode,
    FetchStatus,
    LeadFilter,
    TechProfile,
    WebsiteKind,
    WebsiteProfile,
)
from tests.contract.repos.builders import all_leads, crawl, email, later, place, upsert
from tests.contract.repos.conftest import Harness

DAY = 86_400


async def _fresh(h: Harness, domain: str = "acme.example") -> WebsiteProfile:
    profile = await h.repos.websites.get_fresh(domain, 10 * DAY)
    assert profile is not None
    return profile


def _values(p: WebsiteProfile) -> list[str]:
    return [c.value for c in p.contacts]


async def test_save_and_read_back(harness: Harness) -> None:
    tech = TechProfile(cms=Cms.SHOPIFY, mobile_friendly=True, https=True)
    wid = await harness.repos.websites.save(
        crawl(email("Info@Acme.Example"), title="Acme", tech=tech, enrich_mode=EnrichMode.DEEP)
    )
    again = await harness.repos.websites.save(crawl(email("info@acme.example"), at=later(1)))
    assert wid == again
    got = await _fresh(harness, "ACME.example")
    assert _values(got) == ["info@acme.example"]
    assert got.title == "Acme"
    assert got.tech == tech  # a crawl without tech keeps the stored tech
    assert got.enrich_mode is EnrichMode.KEY_PAGES


async def test_website_save_replaces_snapshot(harness: Harness) -> None:
    await harness.repos.websites.save(crawl(email("a@acme.example"), email("b@acme.example")))
    await harness.repos.websites.save(
        crawl(email("b@acme.example"), email("c@acme.example"), at=later(60), title="New")
    )
    got = await _fresh(harness)
    assert _values(got) == ["b@acme.example", "c@acme.example"]
    assert got.title == "New"
    # a retired contact that is seen again becomes current
    await harness.repos.websites.save(crawl(email("a@acme.example"), at=later(120)))
    assert _values(await _fresh(harness)) == ["a@acme.example"]


@pytest.mark.parametrize(
    "status", [FetchStatus.BLOCKED, FetchStatus.TIMEOUT, FetchStatus.DNS_ERROR]
)
async def test_website_failed_crawl_keeps_contacts(harness: Harness, status: FetchStatus) -> None:
    await harness.repos.websites.save(crawl(email("a@acme.example"), title="Acme"))
    await harness.repos.websites.save(crawl(status=status, at=later(60), pages=0, error="boom"))
    got = await _fresh(harness)
    assert got.fetch_status is status
    assert got.error == "boom"
    assert _values(got) == ["a@acme.example"]
    assert got.title == "Acme"


async def test_website_shallow_crawl_cannot_retire(harness: Harness) -> None:
    await harness.repos.websites.save(crawl(email("a@acme.example"), pages=6))
    await harness.repos.websites.save(crawl(email("b@acme.example"), pages=1, at=later(60)))
    assert _values(await _fresh(harness)) == ["a@acme.example", "b@acme.example"]


async def test_website_mismatch_hides_contacts(harness: Harness) -> None:
    await harness.repos.websites.save(crawl(email("a@acme.example")))
    await harness.repos.websites.save(crawl(mismatch=True, at=later(60)))
    hidden = await _fresh(harness)
    assert hidden.mismatch
    assert hidden.contacts == ()
    await harness.repos.websites.save(crawl(email("a@acme.example"), at=later(120)))
    assert _values(await _fresh(harness)) == ["a@acme.example"]


async def test_website_late_result_ignored(harness: Harness) -> None:
    await harness.repos.websites.save(crawl(email("new@acme.example"), at=later(100)))
    await harness.repos.websites.save(crawl(email("old@acme.example"), at=later(50)))
    got = await _fresh(harness)
    assert _values(got) == ["new@acme.example"]
    assert got.crawled_at == later(100)


async def test_get_fresh_ttl(harness: Harness) -> None:
    await harness.repos.websites.save(crawl(domain="ok.example"))
    await harness.repos.websites.save(crawl(domain="bad.example", status=FetchStatus.TIMEOUT))
    harness.clock.advance(2 * DAY)
    assert await harness.repos.websites.get_fresh("ok.example", 2 * DAY) is not None
    assert await harness.repos.websites.get_fresh("ok.example", 2 * DAY - 1) is None
    assert await harness.repos.websites.get_fresh("bad.example", 30 * DAY) is None  # failure TTL
    assert await harness.repos.websites.get_fresh("ok.example", 0) is None
    assert await harness.repos.websites.get_fresh("unknown.example", DAY) is None


async def test_mx_flags_survive_recrawl(harness: Harness) -> None:
    await harness.repos.websites.save(
        crawl(email("a@acme.example", ContactFlag.MX_OK, ContactFlag.ROLE))
    )
    await harness.repos.websites.save(crawl(email("a@acme.example"), at=later(60)))
    got = await _fresh(harness)
    assert got.contacts[0].flags == {ContactFlag.MX_OK}
    await harness.repos.websites.save(
        crawl(email("a@acme.example", ContactFlag.MX_FAIL), at=later(120))
    )
    got = await _fresh(harness)
    assert got.contacts[0].flags == {ContactFlag.MX_FAIL}


async def test_counters_drive_lead_filters(harness: Harness) -> None:
    await upsert(
        harness, place("P1", website_url="https://acme.example/"), WebsiteKind.SITE, "acme.example"
    )
    await harness.repos.websites.save(crawl(email("a@acme.example", ContactFlag.MX_OK)))
    assert len(await all_leads(harness, LeadFilter(has_verified_email=True))) == 1
    await harness.repos.websites.save(crawl(email("b@acme.example"), at=later(60)))
    assert await all_leads(harness, LeadFilter(has_verified_email=True)) == []
    assert len(await all_leads(harness, LeadFilter(has_email=True))) == 1
