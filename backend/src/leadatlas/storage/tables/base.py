"""Declarative base, constraint naming convention and CHECK helpers (05-storage.md 1, 11)."""

from collections.abc import Iterable
from enum import StrEnum

from sqlalchemy import CheckConstraint, MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "pk": "pk_%(table_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
}


class Base(DeclarativeBase):
    """Base of every table class; no relationships are declared anywhere (no lazy loading)."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _quoted(values: Iterable[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def enum_values(enum: type[StrEnum], *, exclude: Iterable[StrEnum] = ()) -> tuple[str, ...]:
    """Return the stored values of ``enum`` in declaration order, without ``exclude``."""
    skip = {str(e) for e in exclude}
    return tuple(str(member) for member in enum if str(member) not in skip)


def enum_check(
    column: str, enum: type[StrEnum], *, name: str | None = None, exclude: Iterable[StrEnum] = ()
) -> CheckConstraint:
    """``CHECK (column IN (...))`` generated from the enum's values (05 section 1).

    A NULL value passes, as for every SQL check; nullability is a column property.
    """
    values = _quoted(enum_values(enum, exclude=exclude))
    return CheckConstraint(f"{column} IN ({values})", name=name or column)


def enum_array_check(
    column: str, enum: type[StrEnum], *, name: str | None = None
) -> CheckConstraint:
    """``CHECK (column <@ ARRAY[...])``: every element of a text array is an enum value."""
    values = _quoted(enum_values(enum))
    return CheckConstraint(f"{column} <@ ARRAY[{values}]::text[]", name=name or column)


def lower_check(column: str) -> CheckConstraint:
    """``CHECK (column = lower(column))`` named ``<column>_lower``."""
    return CheckConstraint(f"{column} = lower({column})", name=f"{column}_lower")
