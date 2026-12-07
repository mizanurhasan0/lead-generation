"""Signed keyset cursors (05-storage.md 8.4). Pure.

Token = ``b64url(payload) + "." + b64url(HMAC-SHA256(key, payload)[:16])`` without padding.
Every decoding failure raises the same ``InvalidInput("invalid cursor")``.
"""

import base64
import binascii
import hashlib
import hmac
import json
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from leadatlas.domain.enums import LeadSort
from leadatlas.domain.errors import InvalidInput
from leadatlas.domain.models import LeadFilter

CURSOR_VERSION = 1
MAX_TOKEN_LEN = 1024
MAC_BYTES = 16
FILTER_HASH_CHARS = 16
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
INVALID = "invalid cursor"

type KeyValue = int | float | str | datetime


@dataclass(frozen=True, slots=True)
class CursorScope:
    """What a cursor must match: query kind, sort name, direction and filter hash."""

    query: str
    sort: str
    descending: bool
    filter_hash: str = ""


@dataclass(frozen=True, slots=True)
class Position:
    """The last row of a page: its sort key and id."""

    key: KeyValue
    id: uuid.UUID


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _canonical(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        items = [_canonical(v) for v in value]
        return sorted(items, key=lambda v: json.dumps(v, sort_keys=True))
    return value


def filter_hash(flt: LeadFilter) -> str:
    """First 16 hex chars of SHA-256 over the canonical filter JSON, without sort fields."""
    data = flt.model_dump(mode="json", exclude={"sort", "descending"})
    text = json.dumps(_canonical(data), separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:FILTER_HASH_CHARS]


def _key_to_json(key: KeyValue) -> int | str:
    if isinstance(key, datetime):
        return (key - EPOCH) // timedelta(microseconds=1)
    if isinstance(key, float):
        return repr(key)
    return key


def encode(signing_key: bytes, scope: CursorScope, pos: Position) -> str:
    """Return the signed token for continuing after ``pos`` within ``scope``."""
    payload = {
        "v": CURSOR_VERSION,
        "q": scope.query,
        "s": scope.sort,
        "d": "desc" if scope.descending else "asc",
        "k": _key_to_json(pos.key),
        "i": str(pos.id),
        "f": scope.filter_hash,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    mac = hmac.new(signing_key, raw, hashlib.sha256).digest()[:MAC_BYTES]
    return f"{_b64(raw)}.{_b64(mac)}"


def _verified_payload(signing_key: bytes, token: str) -> dict[str, Any]:
    if len(token) > MAX_TOKEN_LEN or token.count(".") != 1:
        raise InvalidInput(INVALID)
    body, sig = token.split(".")
    try:
        raw, mac = _unb64(body), _unb64(sig)
    except (binascii.Error, ValueError) as exc:
        raise InvalidInput(INVALID) from exc
    expected = hmac.new(signing_key, raw, hashlib.sha256).digest()[:MAC_BYTES]
    if not hmac.compare_digest(mac, expected):
        raise InvalidInput(INVALID)
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidInput(INVALID) from exc
    if not isinstance(payload, dict):
        raise InvalidInput(INVALID)
    return payload


def decode(signing_key: bytes, token: str, scope: CursorScope, key_kind: str) -> Position:
    """Verify ``token`` against ``scope`` and return the position it encodes.

    ``key_kind`` is ``"int"``, ``"float"``, ``"str"`` or ``"ts"`` and says how ``k`` is read.
    """
    p = _verified_payload(signing_key, token)
    expected = {
        "v": CURSOR_VERSION,
        "q": scope.query,
        "s": scope.sort,
        "d": "desc" if scope.descending else "asc",
        "f": scope.filter_hash,
    }
    if any(p.get(name) != value for name, value in expected.items()):
        raise InvalidInput(INVALID)
    try:
        return Position(key=_key_from_json(p.get("k"), key_kind), id=uuid.UUID(str(p.get("i"))))
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidInput(INVALID) from exc


def _key_from_json(raw: object, key_kind: str) -> KeyValue:
    if key_kind == "str" and isinstance(raw, str):
        return raw
    if key_kind == "float" and isinstance(raw, str):
        value = float(raw)
        if math.isnan(value):
            raise ValueError(INVALID)
        return value
    if isinstance(raw, int) and not isinstance(raw, bool):
        if key_kind == "int":
            return raw
        if key_kind == "ts":
            return EPOCH + timedelta(microseconds=raw)
    raise ValueError(INVALID)


SORT_KEY_KIND: dict[LeadSort, str] = {
    LeadSort.LAST_SEEN: "ts",
    LeadSort.SCORE: "int",
    LeadSort.DISTANCE: "float",
    LeadSort.RATING: "float",
    LeadSort.REVIEW_COUNT: "int",
    LeadSort.NAME: "str",
}
"""How the keyset value of each lead sort is encoded."""

DEFAULT_DESCENDING: dict[LeadSort, bool] = {
    LeadSort.LAST_SEEN: True,
    LeadSort.SCORE: True,
    LeadSort.DISTANCE: False,
    LeadSort.RATING: True,
    LeadSort.REVIEW_COUNT: True,
    LeadSort.NAME: False,
}
"""Default direction of each lead sort (05 8.4)."""


def lead_scope(flt: LeadFilter) -> CursorScope:
    """Cursor scope of a lead query."""
    descending = DEFAULT_DESCENDING[flt.sort] if flt.descending is None else flt.descending
    return CursorScope("lead", str(flt.sort), descending, filter_hash(flt))
