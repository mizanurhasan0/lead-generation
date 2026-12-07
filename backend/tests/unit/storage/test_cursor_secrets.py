"""Signed cursors (05 8.4) and secrets at rest (05 9)."""

import math
import uuid
from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from leadatlas.domain import (
    ConfigError,
    InvalidInput,
    LeadFilter,
    LeadSort,
    PhoneLineType,
    StorageError,
)
from leadatlas.storage import cursor
from leadatlas.storage.secrets import SecretBox, cursor_key

KEY = b"k" * 32
ID = uuid.UUID(int=42)


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("int", 7),
        ("float", 4.25),
        ("float", math.inf),
        ("float", -1.0),
        ("str", "café"),
        ("ts", datetime(2026, 5, 1, 12, 0, 0, 123456, tzinfo=UTC)),
    ],
)
def test_roundtrip(kind: str, value: cursor.KeyValue) -> None:
    scope = cursor.CursorScope("lead", "rating", descending=True, filter_hash="abc")
    token = cursor.encode(KEY, scope, cursor.Position(value, ID))
    assert "=" not in token
    assert cursor.decode(KEY, token, scope, kind) == cursor.Position(value, ID)


def test_rejections() -> None:
    scope = cursor.CursorScope("lead", "rating", descending=True)
    token = cursor.encode(KEY, scope, cursor.Position(1.0, ID))
    bad_scopes = [
        cursor.CursorScope("job", "rating", descending=True),
        cursor.CursorScope("lead", "name", descending=True),
        cursor.CursorScope("lead", "rating", descending=False),
        cursor.CursorScope("lead", "rating", descending=True, filter_hash="x"),
    ]
    for other in bad_scopes:
        with pytest.raises(InvalidInput, match="invalid cursor"):
            cursor.decode(KEY, token, other, "float")
    for broken in [token + "A", "a.b.c", "x" * 1025, "@@@.@@@", "e30.AAAA"]:
        with pytest.raises(InvalidInput):
            cursor.decode(KEY, broken, scope, "float")
    with pytest.raises(InvalidInput):
        cursor.decode(b"other" * 8, token, scope, "float")
    with pytest.raises(InvalidInput):
        cursor.decode(KEY, token, scope, "int")  # a float key is not an int key
    nan = cursor.encode(KEY, scope, cursor.Position(math.nan, ID))
    with pytest.raises(InvalidInput):
        cursor.decode(KEY, nan, scope, "float")


def test_filter_hash_canonical() -> None:
    a = LeadFilter(phone_line_type=frozenset({PhoneLineType.MOBILE, PhoneLineType.VOIP}))
    b = LeadFilter(phone_line_type=frozenset({PhoneLineType.VOIP, PhoneLineType.MOBILE}))
    assert cursor.filter_hash(a) == cursor.filter_hash(b)
    assert cursor.filter_hash(LeadFilter(sort=LeadSort.NAME)) == cursor.filter_hash(LeadFilter())
    assert cursor.filter_hash(LeadFilter(country="BD")) != cursor.filter_hash(LeadFilter())
    assert cursor.lead_scope(LeadFilter(sort=LeadSort.NAME)).descending is False
    assert cursor.lead_scope(LeadFilter(descending=False)).descending is False


def test_secret_roundtrip_and_rotation() -> None:
    old = SecretStr("o" * 40)
    new = SecretStr("n" * 40)
    token = SecretBox(old).encrypt("smtp-password")
    assert "smtp-password" not in token
    rotated_box = SecretBox(new, [old])
    assert rotated_box.decrypt(token).get_secret_value() == "smtp-password"
    fresh = rotated_box.rotate(token)
    assert SecretBox(new).decrypt(fresh).get_secret_value() == "smtp-password"
    with pytest.raises(StorageError, match="cannot be decrypted"):
        SecretBox(new).decrypt(token)
    with pytest.raises(StorageError):
        SecretBox(new).rotate("garbage")
    assert "o" * 40 not in repr(rotated_box)
    with pytest.raises(ConfigError):
        SecretBox(SecretStr("short"))
    assert cursor_key(old) != cursor_key(new)
    assert len(cursor_key(old)) == 32
