"""Business identity: text normalisation, fingerprint, keys and candidate resolution (05 §3).

Pure functions. The in-memory fake repository uses them too, so both implementations apply
exactly the same dedup rules.
"""

import hashlib
import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from leadatlas.storage.records import BusinessRecord

FINGERPRINT_VERSION = "1"
COORD_BUCKETS_PER_DEGREE = 10_000  # about 11 m per bucket (05 3.2 step 3)
ID_KINDS = ("place_id", "cid", "data_id")
ID_PREFIX = {"place_id": "pid", "cid": "cid", "data_id": "did"}
_KEEP_CATEGORIES = ("L", "M", "N")


def norm_text(value: str) -> str:
    """NFKC, casefold, every non letter/mark/number character to a space, collapse spaces.

    Combining marks are kept on purpose: removing them corrupts Bangla and other Indic text.
    """
    folded = unicodedata.normalize("NFKC", value).casefold()
    chars = (ch if unicodedata.category(ch)[0] in _KEEP_CATEGORIES else " " for ch in folded)
    return " ".join("".join(chars).split())


def _coord_bucket(value: float) -> int:
    return math.floor(value * COORD_BUCKETS_PER_DEGREE + 0.5)


def fingerprint(
    name: str,
    address_parts: Sequence[str | None],
    address_full: str | None,
    location: tuple[float, float] | None,
) -> str | None:
    """Return ``"1:<sha256>"`` over name, address and coordinate bucket, or ``None``.

    ``address_parts`` are street, city, postal code, region and country code, used only when
    ``address_full`` is ``None``. A name alone is not an identity, so without both an address
    and a location the result is ``None``.
    """
    n = norm_text(name)
    if address_full is not None:
        a = norm_text(address_full)
    else:
        a = norm_text(" ".join(p for p in address_parts if p is not None))
    c = "" if location is None else f"{_coord_bucket(location[0])},{_coord_bucket(location[1])}"
    if a == "" and c == "":
        return None
    digest = hashlib.sha256(f"{n}|{a}|{c}".encode()).hexdigest()
    return f"{FINGERPRINT_VERSION}:{digest}"


def record_fingerprint(rec: BusinessRecord) -> str | None:
    """Fingerprint computed from the stored values of ``rec``."""
    location = None if rec.lat is None or rec.lng is None else (rec.lat, rec.lng)
    parts = (rec.street, rec.city, rec.postal_code, rec.region, rec.country_code)
    return fingerprint(rec.name, parts, rec.address_full, location)


def id_key(kind: str, value: str) -> str:
    """Prefixed id key, e.g. ``pid:ChIJ...`` (same strings as ``PlaceIds.dedup_key``)."""
    return f"{ID_PREFIX[kind]}:{value}"


def record_id_keys(rec: BusinessRecord) -> tuple[str, ...]:
    """Id keys of the current (non-null) Google ids of ``rec``."""
    return tuple(
        id_key(kind, value) for kind in ID_KINDS if (value := getattr(rec, kind)) is not None
    )


def lock_key(key: str) -> int:
    """Signed 64-bit advisory lock key of an identity key."""
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)


def lock_keys(id_keys: Sequence[str], fp: str | None) -> tuple[int, ...]:
    """Advisory lock keys of every identity key, ascending (one global order, 05 3.3)."""
    keys = list(id_keys)
    if fp is not None:
        keys.append(f"fp:{fp}")
    return tuple(sorted({lock_key(k) for k in keys}))


def is_id_match(candidate: BusinessRecord, incoming: BusinessRecord) -> bool:
    """Shares a current id with ``incoming`` or holds one of its id keys in ``prior_ids``."""
    for kind in ID_KINDS:
        value = getattr(incoming, kind)
        if value is None:
            continue
        if getattr(candidate, kind) == value or id_key(kind, value) in candidate.prior_ids:
            return True
    return False


def is_compatible(candidate: BusinessRecord, incoming: BusinessRecord) -> bool:
    """For each id kind at most one side has a value."""
    return all(
        getattr(candidate, kind) is None or getattr(incoming, kind) is None for kind in ID_KINDS
    )


@dataclass(frozen=True, slots=True)
class Resolution:
    """Which stored row receives the incoming record; ``target is None`` means insert."""

    target: BusinessRecord | None
    merge_away: tuple[BusinessRecord, ...] = ()


def _order(rec: BusinessRecord) -> tuple[object, ...]:
    return (rec.first_seen_at, rec.id)


def resolve(incoming: BusinessRecord, candidates: Sequence[BusinessRecord]) -> Resolution:
    """Choose the target row among ``candidates`` (05 3.3 steps 3 and 4).

    Id matches win; the earliest ``(first_seen_at, id)`` survives and the other id matches are
    merged into it. Without an id match the earliest compatible fingerprint match is the target.
    """
    ordered = sorted(candidates, key=_order)
    id_matches = [c for c in ordered if is_id_match(c, incoming)]
    if id_matches:
        return Resolution(target=id_matches[0], merge_away=tuple(id_matches[1:]))
    fp = incoming.fingerprint
    fp_matches = [
        c for c in ordered if fp is not None and c.fingerprint == fp and is_compatible(c, incoming)
    ]
    if fp_matches:
        return Resolution(target=fp_matches[0])
    return Resolution(target=None)
