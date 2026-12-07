"""What ``tests.fakes`` hands out: one import for every shared fake (11-quality.md section 4.1)."""

from inspect import isclass, isfunction

import tests.fakes
from tests.fakes import repos

REPOSITORY_FAKES = (
    "InMemoryBusinessRepo",
    "InMemoryJobRepo",
    "InMemoryWebsiteRepo",
    "MemoryStore",
    "in_memory_repositories",
)


def test_repository_fakes_are_exported_from_the_package() -> None:
    for name in REPOSITORY_FAKES:
        assert name in tests.fakes.__all__, name
        assert getattr(tests.fakes, name) is getattr(repos, name), name


def test_no_public_fake_is_missing_from_all() -> None:
    """A fake or factory reachable as ``tests.fakes.<name>`` must also be listed in ``__all__``."""
    public = {
        name
        for name, obj in vars(tests.fakes).items()
        if not name.startswith("_")
        and (isclass(obj) or isfunction(obj))
        and obj.__module__.startswith("tests.")
    }
    missing = public - set(tests.fakes.__all__)
    assert missing == set(), missing
