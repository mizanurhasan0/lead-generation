from enum import StrEnum

import pytest

from leadatlas.domain import CheckLevel, enums
from leadatlas.domain.enums import ALL_ENUMS, Weekday


@pytest.mark.parametrize("enum_cls", ALL_ENUMS, ids=lambda e: e.__name__)
def test_values_are_lower_case_member_names(enum_cls: type[StrEnum]) -> None:
    assert issubclass(enum_cls, StrEnum)
    for member in enum_cls:
        assert member.value == member.name.lower()


def test_all_enums_lists_every_enum_in_module() -> None:
    declared = {
        obj
        for obj in vars(enums).values()
        if isinstance(obj, type) and issubclass(obj, StrEnum) and obj is not StrEnum
    }
    assert declared == set(ALL_ENUMS)
    assert len(ALL_ENUMS) == 32


def test_check_level_is_one_of_the_domain_enums() -> None:
    """D8: the doctor's levels are an ordinary domain enum, the one ``CheckResult`` carries."""
    assert enums.CheckLevel is CheckLevel
    assert CheckLevel in ALL_ENUMS
    assert [(member.name, member.value) for member in CheckLevel] == [
        ("OK", "ok"),
        ("WARN", "warn"),
        ("FAIL", "fail"),
        ("SKIP", "skip"),
    ]


def test_enrich_mode_depth_order() -> None:
    assert enums.EnrichMode.DEEP.covers(enums.EnrichMode.KEY_PAGES)
    assert enums.EnrichMode.KEY_PAGES.covers(enums.EnrichMode.KEY_PAGES)
    assert not enums.EnrichMode.HOMEPAGE.covers(enums.EnrichMode.KEY_PAGES)


def test_weekday_order_starts_monday() -> None:
    values = [d.value for d in Weekday]
    assert values[0] == "monday"
    assert values[-1] == "sunday"
    assert len(Weekday) == 7
