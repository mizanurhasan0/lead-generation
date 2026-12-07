"""E4: the column registry is append-only, unique and profile-consistent (07 §2)."""

import json
from pathlib import Path

import pytest

from leadatlas.domain import ExportProfile, LeadView
from leadatlas.export import COLUMNS, EXPORT_SCHEMA_VERSION, ColType, build_row, columns_for
from leadatlas.export.rows import canonical_cell
from tests.unit.export.fixture_leads import fixture_leads

GOLDEN = Path(__file__).parent / "golden"


def _registry() -> list[list[object]]:
    return [[c.key, c.header, c.type.value, sorted(p.value for p in c.profiles)] for c in COLUMNS]


def test_golden_v1_is_a_prefix_of_the_registry() -> None:
    golden = json.loads((GOLDEN / "columns_v1.json").read_text(encoding="utf-8"))
    assert _registry()[: len(golden)] == golden
    assert len(golden) == 79


def test_keys_and_headers_are_unique() -> None:
    keys = [c.key for c in COLUMNS]
    headers = [c.header for c in COLUMNS]
    assert len(set(keys)) == len(keys)
    assert len(set(headers)) == len(headers)


def test_compact_is_exactly_the_first_21_columns_and_a_subset_of_full() -> None:
    compact = columns_for(ExportProfile.COMPACT)
    full = columns_for(ExportProfile.FULL)
    assert compact == COLUMNS[:21]
    assert full == COLUMNS
    assert set(compact) <= set(full)


def test_schema_version_and_since() -> None:
    assert EXPORT_SCHEMA_VERSION == 1
    assert all(c.since <= EXPORT_SCHEMA_VERSION for c in COLUMNS)


def test_floats_have_decimals_and_only_floats() -> None:
    for col in COLUMNS:
        assert (col.decimals is not None) == (col.type is ColType.FLOAT), col.key


@pytest.mark.parametrize("lead", fixture_leads(), ids=lambda lead: str(lead.business_id)[-1])
def test_every_getter_is_total_on_the_fixture_leads(lead: LeadView) -> None:
    row = build_row(lead, COLUMNS)
    assert len(row) == len(COLUMNS)


def test_selection_values_follow_the_ranking_rules() -> None:
    lead = fixture_leads()[0]
    values = dict(zip((c.key for c in COLUMNS), build_row(lead, COLUMNS), strict=True))
    assert values["email"] == "info@dhakadental.com.bd"
    assert values["email_verified"] is True
    assert values["email_flags"] == ("own_domain", "role", "mx_ok", "on_contact_page")
    assert values["emails_all"] == ("info@dhakadental.com.bd", "dr.rahman@gmail.com")
    assert values["website_phones"] == ("+8801712345678",)
    assert values["linkedin"] is None
    assert values["pixels"] == ("meta", "google_analytics")
    assert values["categories"] == ("Dental clinic", "Dentist, Orthodontist", "Cosmetic dentist")
    assert values["hours"] == {
        "monday": ["9 AM\N{EN DASH}9 PM"],
        "tuesday": ["9 AM\N{EN DASH}1 PM", "3\N{EN DASH}9 PM"],
        "friday": [],
    }
    assert list(values["attributes"]) == ["Accessibility", "Payments"]  # type: ignore[arg-type]
    assert values["distance_m"] == 1235
    assert values["fetched_at"] == "2026-11-27T10:15:30Z"


def test_mismatched_site_exports_no_contacts_and_unverified_is_none() -> None:
    by_key = {c.key: c for c in COLUMNS}
    mismatch, german = fixture_leads()[4], fixture_leads()[1]
    assert by_key["email"].getter(mismatch) is None
    assert canonical_cell(by_key["contacts"], by_key["contacts"].getter(mismatch)) is None
    assert by_key["email_verified"].getter(german) is None  # no MX flag: not "invalid"


def test_mx_fail_gives_false() -> None:
    by_key = {c.key: c for c in COLUMNS}
    lead = fixture_leads()[0]
    site = lead.website
    assert site is not None
    only_gmail = site.model_copy(update={"contacts": (site.contacts[1],)})
    assert by_key["email_verified"].getter(lead.model_copy(update={"website": only_gmail})) is False
