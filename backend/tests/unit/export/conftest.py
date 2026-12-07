"""Fixtures shared by the export tests."""

import errno
import os
from pathlib import Path

import pytest


@pytest.fixture
def no_hard_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``os.link`` fail as on a filesystem that does not support hard links."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(os, "link", refuse)


@pytest.fixture
def failing_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``Path.replace`` fail with an I/O error."""

    def fail(_self: Path, _target: Path) -> Path:
        raise OSError(errno.EIO, "input/output error")

    monkeypatch.setattr(Path, "replace", fail)
