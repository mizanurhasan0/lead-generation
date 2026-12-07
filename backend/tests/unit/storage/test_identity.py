"""Pure identity rules: text normalisation, fingerprint, keys, candidate resolution (05 3.1-3.3)."""

import uuid
from dataclasses import replace

import pytest

from leadatlas.domain import WebsiteKind
from leadatlas.storage.identity import (
    fingerprint,
    is_compatible,
    lock_key,
    lock_keys,
    norm_text,
    record_id_keys,
    resolve,
)
from leadatlas.storage.mappers.business import place_to_record
from leadatlas.storage.records import BusinessRecord
from tests.fakes.clock import DEFAULT_START
from tests.fakes.factories import make_place


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Café   DU-Monde!! ", "café du monde"),
        ("\uff21\uff22\uff23\u3000\uff11\uff12\uff13", "abc 123"),  # NFKC folds full-width forms
        ("Straße", "strasse"),  # casefold
        ("ঢাকা ডেন্টাল", "ঢাকা ডেন্টাল"),  # Bangla vowel signs and virama are kept
        ("a\u0301b", "\u00e1b"),  # NFKC composes the combining accent
        ("—", ""),
    ],
)
def test_norm_text_table(raw: str, expected: str) -> None:
    assert norm_text(raw) == expected


def test_fingerprint_rules() -> None:
    fp = fingerprint("Acme", (), "1 Main St", (23.78084, 90.41064))
    assert fp is not None
    assert fp.startswith("1:")
    assert len(fp) == 66
    # same 1e-4 bucket, different punctuation and case
    assert fingerprint("ACME!", (), "1 main st.", (23.780836, 90.410641)) == fp
    assert fingerprint("Acme", (), "1 Main St", (23.7811, 90.41064)) != fp
    assert fingerprint("Acme", (), None, None) is None  # a name alone is not an identity
    from_parts = fingerprint("Acme", ("1 Main St", None, None, None, None), None, None)
    assert from_parts == fingerprint("Acme", (), "1 Main St", None)
    assert fingerprint("Acme", (), None, (1.0, 2.0)) is not None
    assert fingerprint("Acme", (), "", None) is None


def _rec(**fields: object) -> BusinessRecord:
    base: dict[str, object] = {
        "name": "Acme",
        "last_source": "fast_search",
        "first_seen_at": DEFAULT_START,
        "last_seen_at": DEFAULT_START,
        "updated_at": DEFAULT_START,
        "id": uuid.uuid4(),
    }
    return BusinessRecord(**{**base, **fields})  # type: ignore[arg-type]


def test_keys_and_locks() -> None:
    rec = _rec(place_id="P", cid="1", data_id="0x1:0x2")
    assert record_id_keys(rec) == ("pid:P", "cid:1", "did:0x1:0x2")
    keys = lock_keys(record_id_keys(rec), "1:abc")
    assert list(keys) == sorted(keys)
    assert len(keys) == 4
    assert -(2**63) <= lock_key("pid:P") < 2**63
    assert lock_key("pid:P") == lock_key("pid:P")


def test_resolve() -> None:
    incoming = _rec(place_id="P", cid="1", fingerprint="1:x", id=None)
    older = _rec(cid="1", first_seen_at=DEFAULT_START.replace(year=2025))
    newer = _rec(place_id="P")
    by_prior = _rec(prior_ids=("pid:P",), first_seen_at=DEFAULT_START.replace(year=2027))
    fp_only = _rec(fingerprint="1:x", data_id="0xd")
    res = resolve(incoming, [newer, by_prior, older, fp_only])
    assert res.target is older
    assert [r.id for r in res.merge_away] == [newer.id, by_prior.id]
    idless = replace(incoming, place_id=None, cid=None)
    assert resolve(idless, [fp_only]).target is fp_only
    clash = replace(incoming, place_id=None, cid=None, data_id="0xe")
    assert not is_compatible(fp_only, clash)
    assert resolve(clash, [fp_only]).target is None


def test_place_to_record_normalises_text() -> None:
    place = make_place(
        "P1",
        name="x" * 400,
        description=" ",
        categories=("Dentist", "Dentist", "  "),
        website_url="https://a.example/",
        hours={"monday": ("9-5",)},
        attributes={"Service": ("Wi-Fi", " ", "Wi-Fi"), " ": ("x",)},
    )
    rec = place_to_record(place, None, WebsiteKind.SITE, "A.Example")
    assert len(rec.name) == 300
    assert rec.description is None
    assert rec.categories == ("Dentist",)
    assert rec.website_domain == "a.example"
    assert rec.hours == {"monday": ("9-5",)}
    assert rec.attributes == {"Service": ("Wi-Fi",)}
    assert rec.fingerprint is None
    other = place_to_record(place, None, WebsiteKind.SOCIAL_ONLY, "a.example")
    assert other.website_domain is None
