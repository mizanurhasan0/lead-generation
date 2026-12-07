import copy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from leadatlas.domain.base import FrozenMap, UtcDatetime, freeze_mapping


def test_frozen_map_is_read_only_mapping() -> None:
    source = {"a": 1}
    frozen = freeze_mapping(source)
    source["b"] = 2
    assert dict(frozen) == {"a": 1}
    assert len(frozen) == 1
    assert frozen == {"a": 1}
    assert not hasattr(frozen, "__setitem__")


def test_frozen_map_hash_copy_and_repr() -> None:
    frozen = FrozenMap({"a": (1, 2)})
    assert hash(frozen) == hash(FrozenMap({"a": (1, 2)}))
    assert copy.deepcopy(frozen) == frozen
    assert repr(FrozenMap()) == "FrozenMap({})"


def test_utc_datetime_rejects_naive_and_converts_to_utc() -> None:
    adapter = TypeAdapter(UtcDatetime)
    with pytest.raises(ValidationError):
        adapter.validate_python(datetime(2026, 1, 1))  # noqa: DTZ001 - naive on purpose
    dhaka = datetime(2026, 1, 1, 6, tzinfo=timezone(timedelta(hours=6)))
    value = adapter.validate_python(dhaka)
    assert value.tzinfo is UTC
    assert value == dhaka
