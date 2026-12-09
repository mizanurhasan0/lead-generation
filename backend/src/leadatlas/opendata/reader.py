"""Stream an open-data file into batches: bounded lines, counted skips, careful dedup."""

import math
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, Protocol

from leadatlas.domain import OpenDataUnavailable, OpenPlace
from leadatlas.opendata.overture import Skip

BATCH_SIZE: Final = 2000
MAX_LINE_BYTES: Final = 1_000_000
"""A place record is a few kilobytes; a longer line is not one and is never held in memory."""

SAME_PLACE_M: Final = 150.0
"""The lead board's name-match distance: further apart, equal records are two branches."""

_M_PER_DEG: Final = 111_195.0
_LAT_CELL: Final = SAME_PLACE_M / _M_PER_DEG
_LNG_CELL: Final = 0.01  # at least SAME_PLACE_M wide below 82 degrees of latitude


class LineParser(Protocol):
    """Turns one line of a data file into a place, or says why not."""

    def read(self, line: str) -> OpenPlace | Skip:
        """The place on ``line``, or why there is none."""
        ...


@dataclass(slots=True)
class ReadStats:
    """Counts of one pass over the file; ``skipped`` lines could not be used at all."""

    lines: int = 0
    skipped: int = 0


@dataclass(frozen=True, slots=True)
class _Kept:
    lat: float
    lng: float
    facts: tuple[str | None, ...]
    """Email, website, social page, category path and address."""
    rank: float
    """Confidence as the filters see it: an unknown one passes every filter."""


def _name_key(name: str) -> str:
    return "".join(
        c for c in name.casefold() if c.isalnum() or c in "+#" or unicodedata.category(c)[0] == "M"
    )


def _metres(a: _Kept, b: _Kept) -> float:
    east = (a.lng - b.lng) * math.cos(math.radians(a.lat))
    return math.hypot(a.lat - b.lat, east) * _M_PER_DEG


class _Repeats:
    """Remembers kept places; a repeat is dropped only when nothing would be lost with it."""

    def __init__(self) -> None:
        self._ids: set[str] = set()
        self._near: dict[tuple[str, str, int, int], list[_Kept]] = {}

    def seen(self, place: OpenPlace) -> bool:
        """Whether ``place`` repeats a kept one; when it does not, it is remembered."""
        if place.source_id in self._ids:
            return True
        name = _name_key(place.name)
        if place.phone is not None and name:
            facts = (
                place.email,
                place.website_url,
                place.social_url,
                place.category_path,
                place.address,
            )
            rank = math.inf if place.confidence is None else place.confidence
            here = _Kept(place.location.lat, place.location.lng, facts, rank)
            y, x = math.floor(here.lat / _LAT_CELL), math.floor(here.lng / _LNG_CELL)
            e164 = place.phone.e164
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for kept in self._near.get((name, e164, y + dy, x + dx), ()):
                        adds = here.rank > kept.rank or any(
                            new is not None and new != old
                            for new, old in zip(here.facts, kept.facts, strict=True)
                        )
                        if not adds and _metres(here, kept) <= SAME_PLACE_M:
                            return True
            self._near.setdefault((name, e164, y, x), []).append(here)
        self._ids.add(place.source_id)
        return False


def _lines(stream: IO[bytes]) -> Iterator[str | None]:
    """Non-blank lines; ``None`` for one that is too long or not UTF-8."""
    while raw := stream.readline(MAX_LINE_BYTES + 1):
        if len(raw) > MAX_LINE_BYTES and not raw.endswith(b"\n"):
            while (rest := stream.readline(MAX_LINE_BYTES)) and not rest.endswith(b"\n"):
                pass
            yield None
            continue
        if not raw.strip(b"\x1e \r\n"):
            continue
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError:
            yield None


def read_batches(
    path: Path, parser: LineParser, size: int = BATCH_SIZE, stats: ReadStats | None = None
) -> Iterator[list[OpenPlace]]:
    """Yield the file's places in batches, counting into ``stats`` (reset first).

    Repeats of an id are dropped, as are records with the same name and phone close by that add
    nothing: no new contact, category or address, and no better confidence. Raises
    ``OpenDataUnavailable`` at the end when most lines were unusable, so a caller that stores
    inside one transaction keeps what it had.
    """
    stats = ReadStats() if stats is None else stats
    stats.lines = stats.skipped = 0
    repeats = _Repeats()
    batch: list[OpenPlace] = []
    try:
        with path.open("rb") as stream:
            for line in _lines(stream):
                stats.lines += 1
                place = Skip.UNUSABLE if line is None else parser.read(line)
                if not isinstance(place, OpenPlace):
                    stats.skipped += place is Skip.UNUSABLE
                    continue
                if repeats.seen(place):
                    continue
                batch.append(place)
                if len(batch) >= size:
                    yield batch
                    batch = []
    except OSError as exc:
        msg = f"cannot read the open-data file ({type(exc).__name__})"
        raise OpenDataUnavailable(msg) from exc
    if stats.skipped * 2 > stats.lines:
        msg = (
            f"{stats.skipped} of {stats.lines} lines could not be used; the earlier import was kept"
        )
        raise OpenDataUnavailable(msg)
    if batch:
        yield batch
