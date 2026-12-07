"""Normalizers for the two structured fields: opening hours and "about" attributes.

Both are shape-tolerant (02-maps.md sections 1.4 and 2.7): entries that do not match the
expected shape are skipped rather than guessed. Positions inside an attribute group come
from the path table.
"""

from collections.abc import Callable

from leadatlas.domain import Weekday
from leadatlas.maps.parser_normalize import clean_text
from leadatlas.maps.parser_types import RecordCtx, dig

type Hours = dict[Weekday, tuple[str, ...]]
type Attributes = dict[str, tuple[str, ...]]

MAX_HOURS_ENTRIES = 14
DAY_NAME_SPAN = 3
"""The day name is the first weekday string among an entry's first three elements."""
MAX_SLOTS_PER_DAY = 6
MAX_GROUPS = 40
MAX_OPTIONS = 60
MAX_NAME_CHARS = 80

_THIN_SPACES = str.maketrans({"\u00a0": " ", "\u202f": " ", "\u2009": " "})
_WEEKDAYS = {day.value: day for day in Weekday}


def hours(raw: object, _ctx: RecordCtx) -> Hours | None:
    """Raw opening-slot text per weekday, first entry per day wins; ``None`` when no day parses."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_HOURS_ENTRIES:
        return None
    result: Hours = {}
    for entry in raw:
        if not isinstance(entry, list):
            continue
        day = _day_of(entry)
        if day is None or day in result:
            continue
        slots = _slots_of(entry)
        if slots is not None:
            result[day] = slots
    return result or None


def _day_of(entry: list[object]) -> Weekday | None:
    for item in entry[:DAY_NAME_SPAN]:
        if isinstance(item, str) and len(item) <= MAX_NAME_CHARS:
            day = _WEEKDAYS.get(item.strip().casefold())
            if day is not None:
                return day
    return None


def _slots_of(entry: list[object]) -> tuple[str, ...] | None:
    """Slots from the first list element shaped like a slot list, else ``None``.

    A slot list holds only strings or lists that start with a string; an empty list is a
    slot list too (a day without slots). Dates (``[2026, 11, 26]``) and holiday notes
    (``["Holiday hours", "Holiday", 1]``) are not, so they are never read as slot text.
    """
    for item in entry:
        if not isinstance(item, list) or not all(_slot_raw(slot) is not None for slot in item):
            continue
        slots: list[str] = []
        for slot in item:
            raw = _slot_raw(slot)
            value = None if raw is None else _slot_text(raw)
            if value is not None:
                slots.append(value)
            if len(slots) == MAX_SLOTS_PER_DAY:
                break
        return tuple(slots)
    return None


def _slot_raw(slot: object) -> str | None:
    return slot if isinstance(slot, str) else _first_string(slot)


def _first_string(value: object) -> str | None:
    head = next(iter(value), None) if isinstance(value, list) else None
    return head if isinstance(head, str) else None


def _slot_text(raw: str) -> str | None:
    value = " ".join(raw.translate(_THIN_SPACES).split())
    return value or None


def attributes(
    *,
    group_name: tuple[int, ...],
    group_options: tuple[int, ...],
    option_name: tuple[int, ...],
    option_flag: tuple[int, ...],
) -> Callable[[object, RecordCtx], Attributes | None]:
    """Group name to the tuple of enabled option names; groups with none enabled are left out."""

    def normalize(raw: object, _ctx: RecordCtx) -> Attributes | None:
        if not isinstance(raw, list):
            return None
        result: Attributes = {}
        for group in raw:
            name = clean_text(dig(group, group_name), MAX_NAME_CHARS)
            options = dig(group, group_options)
            if name is None or not isinstance(options, list) or name in result:
                continue
            enabled = _enabled(options, option_name, option_flag)
            if enabled:
                result[name] = enabled
            if len(result) == MAX_GROUPS:
                break
        return result

    return normalize


def _enabled(
    options: list[object], option_name: tuple[int, ...], option_flag: tuple[int, ...]
) -> tuple[str, ...]:
    names: dict[str, None] = {}
    for option in options[:MAX_OPTIONS]:
        flag = dig(option, option_flag)
        name = clean_text(dig(option, option_name), MAX_NAME_CHARS)
        if type(flag) is int and flag == 1 and name is not None:
            names.setdefault(name, None)
    return tuple(names)


def entries_with_code(*, code: tuple[int, ...], value: int) -> Callable[[object], object]:
    """Selector keeping the list entries whose ``code`` position holds the int ``value``.

    Returns ``None`` (treated as absent) when no entry matches.
    """

    def select(raw: object) -> object:
        if not isinstance(raw, list):
            return None
        kept = [e for e in raw if type(dig(e, code)) is int and dig(e, code) == value]
        return kept or None

    return select
