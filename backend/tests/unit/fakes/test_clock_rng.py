from datetime import UTC, datetime, timedelta, timezone

import pytest

from tests.fakes import DEFAULT_START, FakeClock, FakeRng


def test_clock_starts_at_default_and_advances() -> None:
    clock = FakeClock()
    assert clock.now() == DEFAULT_START
    clock.advance(1.5)
    assert clock.now() == DEFAULT_START + timedelta(seconds=1.5)
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(-1)


def test_clock_start_must_be_aware_and_is_utc() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        FakeClock(datetime(2026, 1, 1))  # noqa: DTZ001 - naive on purpose
    start = datetime(2026, 1, 1, 6, tzinfo=timezone(timedelta(hours=6)))
    assert FakeClock(start).now().tzinfo is UTC


async def test_sleep_advances_instantly_and_records() -> None:
    clock = FakeClock()
    await clock.sleep(30)
    await clock.sleep(-1)
    assert clock.sleeps == [30, -1]
    assert clock.now() == DEFAULT_START + timedelta(seconds=30)


def test_seeded_rng_is_reproducible() -> None:
    a, b = FakeRng(seed=7), FakeRng(seed=7)
    draws_a = (a.uniform(0, 1), a.gauss(0, 1), a.shuffle(range(10)))
    draws_b = (b.uniform(0, 1), b.gauss(0, 1), b.shuffle(range(10)))
    assert draws_a == draws_b
    assert 0 <= draws_a[0] <= 1
    assert sorted(draws_a[2]) == list(range(10))
    assert [name for name, _ in a.calls] == ["uniform", "gauss", "shuffle"]


def test_scripted_rng_returns_script_in_order() -> None:
    rng = FakeRng.scripted(uniform=[0.25, 0.75], gauss=[3.0], permutations=[[2, 0, 1]])
    assert rng.uniform(0, 1) == 0.25
    assert rng.uniform(1, 0) == 0.75
    assert rng.gauss(0, 1) == 3.0
    assert rng.shuffle("abc") == ("c", "a", "b")
    assert rng.shuffle("abc") == ("a", "b", "c")


def test_scripted_rng_errors() -> None:
    rng = FakeRng.scripted(uniform=[5.0], permutations=[[0, 0]])
    with pytest.raises(ValueError, match="outside"):
        rng.uniform(0, 1)
    with pytest.raises(LookupError, match="uniform"):
        rng.uniform(0, 1)
    with pytest.raises(LookupError, match="gauss"):
        rng.gauss(0, 1)
    with pytest.raises(ValueError, match="does not fit"):
        rng.shuffle("ab")


def test_shuffle_does_not_modify_input() -> None:
    items = [1, 2, 3, 4]
    FakeRng(seed=3).shuffle(items)
    assert items == [1, 2, 3, 4]
