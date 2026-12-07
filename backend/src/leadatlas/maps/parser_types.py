"""Building blocks of the declarative path table (02-maps.md section 1.1).

The table itself lives in ``paths.py``; this module holds the types it is made of, the
null-safe ``dig`` accessor and the parser limits.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, StrEnum


class Anchor(StrEnum):
    """What a candidate path is relative to."""

    BUSINESS = "business"
    ROOT = "root"


class PayloadKind(StrEnum):
    """Which kind of payload a record came from."""

    SEARCH = "search"
    PLACE = "place"


ALL_KINDS: frozenset[PayloadKind] = frozenset(PayloadKind)


class Missing(Enum):
    """Marker for "no value at this path" (distinct from a JSON ``null``)."""

    MISSING = "missing"


MISSING = Missing.MISSING


def dig(node: object, path: tuple[int, ...]) -> object:
    """Follow ``path`` through nested lists; return ``MISSING`` instead of raising.

    Only lists are indexed. A non-list step, an index out of range and a negative index
    all give ``MISSING``. A JSON ``null`` on the way gives ``MISSING`` too; a ``null`` at
    the end of the path is returned as ``None``.
    """
    current = node
    for index in path:
        if not isinstance(current, list) or index < 0 or index >= len(current):
            return MISSING
        current = current[index]
    return current


@dataclass(frozen=True, slots=True)
class Candidate:
    """One place to look for a field, relative to the business array or the payload root."""

    path: tuple[int, ...]
    anchor: Anchor = Anchor.BUSINESS
    scan: bool = False
    kinds: frozenset[PayloadKind] = ALL_KINDS
    note: str = ""
    select: Callable[[object], object] | None = None
    """Narrows the raw value before scan or normalize; ``None`` from it means "absent"."""


@dataclass(frozen=True, slots=True)
class RecordCtx:
    """What a normalizer may look at besides the raw value."""

    business: list[object]
    root: object | None
    kind: PayloadKind
    name: str | None


type Normalizer[T] = Callable[[object, RecordCtx], T | None]
type Validator[T] = Callable[[T], bool]
type Deriver[T] = Callable[[dict[str, object]], T | None]


def _always_valid(_value: object) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class FieldRule[T]:
    """How one ``Place`` field is found: ordered candidates, a normalizer and a validator.

    ``derive`` computes the value from fields resolved earlier. When a candidate also
    wins and the derived value differs, the field is ambiguous and resolves to ``None``.
    """

    field: str
    candidates: tuple[Candidate, ...]
    normalize: Normalizer[T]
    validate: Validator[T] = _always_valid
    dense: bool = False
    derive: Deriver[T] | None = None


@dataclass(frozen=True, slots=True)
class ParserLimits:
    """Size guards of the parser (02-maps.md section 2.9) and its decision thresholds."""

    max_payload_chars: int = 8_000_000
    embedded_min_chars: int = 1_000
    embedded_max_depth: int = 20
    embedded_max_nodes: int = 200_000
    envelope_max_levels: int = 2
    walk_max_depth: int = 40
    walk_max_nodes: int = 1_500_000
    max_records: int = 500
    scan_max_depth: int = 6
    scan_max_nodes: int = 400
    trailing_data_chars: int = 16
    # 02 §2.8: a real search state is ~890 KB, an empty homepage state ~32 KB.
    large_payload_chars: int = 100_000
    unusable_min_records: int = 3
    field_dead_min_places: int = 5
