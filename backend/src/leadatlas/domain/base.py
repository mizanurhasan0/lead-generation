"""Shared building blocks for domain models: the frozen base class and constrained types."""

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import Annotated

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    WrapSerializer,
)

type JsonValue = str | int | float | bool | Sequence[JsonValue] | Mapping[str, JsonValue] | None
"""Any value that serializes to JSON."""


class DomainModel(BaseModel):
    """Base for every domain model: immutable and rejecting unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
"""A timezone-aware datetime; naive values are rejected and aware ones are converted to UTC."""

CountryCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
"""ISO 3166-1 alpha-2 country code, upper case."""

LanguageCode = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")]
"""ISO 639-1 language code, lower case."""

NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
"""A string with at least one character."""

NonNegativeInt = Annotated[int, Field(ge=0)]
"""An integer count, zero or more."""

Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
"""A SHA-256 digest as 64 lower-case hex characters."""


class FrozenMap[K, V](Mapping[K, V]):
    """An immutable, hashable mapping holding a private copy of its input."""

    __slots__ = ("_data",)

    def __init__(self, data: Mapping[K, V] | None = None) -> None:
        self._data: dict[K, V] = dict(data) if data is not None else {}

    def __getitem__(self, key: K) -> V:
        return self._data[key]

    def __iter__(self) -> Iterator[K]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __hash__(self) -> int:
        return hash(frozenset(self._data.items()))

    def __repr__(self) -> str:
        return f"FrozenMap({self._data!r})"


def freeze_mapping[K, V](value: Mapping[K, V]) -> Mapping[K, V]:
    """Return an immutable copy of ``value``."""
    return FrozenMap(value)


def _serialize_mapping(value: object, handler: SerializerFunctionWrapHandler) -> object:
    # The mapping schema serializer expects a plain dict.
    if isinstance(value, FrozenMap):
        return handler(dict(value))
    return handler(value)


FREEZE_MAPPING = AfterValidator(freeze_mapping)
"""``Annotated`` marker: the validated mapping becomes a ``FrozenMap``."""

MAPPING_AS_DICT = WrapSerializer(_serialize_mapping)
"""``Annotated`` marker: serialize a ``FrozenMap`` as a plain dict."""

Counts = Annotated[Mapping[str, NonNegativeInt], FREEZE_MAPPING, MAPPING_AS_DICT]
"""Name mapped to a non-negative count, read-only."""

Ratios = Annotated[
    Mapping[str, Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False)]],
    FREEZE_MAPPING,
    MAPPING_AS_DICT,
]
"""Name mapped to a fraction in 0..1, read-only."""
