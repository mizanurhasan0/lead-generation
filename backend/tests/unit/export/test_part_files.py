"""Temporary files of an export: private, unique, never a user's own ``<out>.part`` (finding 8).

The reviewer's finding 8 of 07-export-cli: temporary files are created with mode 0600 and
``O_EXCL | O_NOFOLLOW``, a user's own ``<out>.part`` is never written nor removed, and the
overwrite guard is checked again when the file is published. Publishing itself is in
``test_publish.py``, concurrent deliveries in ``test_delivery_race.py``.
"""

import asyncio
import os
import stat
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import LeadExporter, files, write_export_to_path
from leadatlas.export.files import open_temp, seal
from tests.unit.export.fixture_leads import fixture_leads


def _names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


async def _leads() -> AsyncIterator[LeadView]:
    for lead in fixture_leads():
        yield lead


def test_temp_files_are_private_and_unique(tmp_path: Path) -> None:
    """Mode 0600, a fresh name per attempt, never the shared ``<name>.part``."""
    target = tmp_path / "x.csv"
    (tmp_path / "x.csv.part").write_bytes(b"user data")
    first_fh, first = open_temp(target, hidden=False)
    second_fh, second = open_temp(target, hidden=True)
    first_fh.close()
    second_fh.close()
    assert first != second
    assert first.name.startswith("x.csv.")
    assert first.name.endswith(".part")
    assert second.name.startswith(".x.csv.")
    assert stat.S_IMODE(first.stat().st_mode) == 0o600
    assert stat.S_IMODE(second.stat().st_mode) == 0o600
    assert (tmp_path / "x.csv.part").read_bytes() == b"user data"


@pytest.fixture
def umask_027() -> Iterator[None]:
    """A known umask, restored afterwards (the test process is single-threaded here)."""
    previous = os.umask(0o027)
    try:
        yield
    finally:
        os.umask(previous)


async def test_cli_write_keeps_the_users_part_file(tmp_path: Path) -> None:
    """A ``<out>.part`` that belongs to the user is neither truncated nor deleted."""
    target = tmp_path / "leads.csv"
    (tmp_path / "leads.csv.part").write_bytes(b"mine")
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    await write_export_to_path(
        exporter, target, _leads(), ExportFormat.CSV, ExportProfile.COMPACT, overwrite=False
    )
    assert (tmp_path / "leads.csv.part").read_bytes() == b"mine"
    assert _names(tmp_path) == ["leads.csv", "leads.csv.part"]


async def test_users_part_symlink_is_never_followed(tmp_path: Path) -> None:
    """A ``<out>.part`` that is a symlink to another file is not written through, nor removed."""
    target = tmp_path / "leads.csv"
    victim = tmp_path / "elsewhere.txt"
    victim.write_bytes(b"not ours")
    (tmp_path / "leads.csv.part").symlink_to(victim)
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    await write_export_to_path(
        exporter, target, _leads(), ExportFormat.CSV, ExportProfile.COMPACT, overwrite=False
    )
    assert victim.read_bytes() == b"not ours"
    assert (tmp_path / "leads.csv.part").is_symlink()
    assert _names(tmp_path) == ["elsewhere.txt", "leads.csv", "leads.csv.part"]
    assert not [name for name in _names(tmp_path) if name.startswith(".")]


def _hidden_modes(directory: Path) -> list[int]:
    """Permission bits of the hidden files in ``directory`` (the temporary file while it exists)."""
    return [stat.S_IMODE(p.stat().st_mode) for p in directory.iterdir() if p.name.startswith(".")]


@pytest.mark.usefixtures("umask_027")
async def test_temp_file_is_private_and_the_final_file_follows_the_umask(
    tmp_path: Path,
) -> None:
    """The temporary file is 0600 while it is written; the published file is created like any
    other file of the user (here 0640 under umask 027)."""
    target = tmp_path / "leads.csv"
    modes_while_writing: list[int] = []

    async def leads() -> AsyncIterator[LeadView]:
        for lead in fixture_leads():
            modes_while_writing.extend(_hidden_modes(tmp_path))
            yield lead

    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    await write_export_to_path(
        exporter, target, leads(), ExportFormat.CSV, ExportProfile.COMPACT, overwrite=False
    )
    assert modes_while_writing and set(modes_while_writing) == {0o600}
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert _names(tmp_path) == ["leads.csv"]


async def test_cli_write_rechecks_the_overwrite_guard_at_publish(tmp_path: Path) -> None:
    """A file that appears at ``--out`` during the export is not replaced."""
    target = tmp_path / "leads.csv"

    async def leads_then_conflict() -> AsyncIterator[LeadView]:
        async for lead in _leads():
            yield lead
        target.write_bytes(b"appeared meanwhile")

    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    with pytest.raises(FileExistsError):
        await write_export_to_path(
            exporter,
            target,
            leads_then_conflict(),
            ExportFormat.CSV,
            ExportProfile.COMPACT,
            overwrite=False,
        )
    assert target.read_bytes() == b"appeared meanwhile"
    assert _names(tmp_path) == ["leads.csv"]


async def test_an_export_into_a_missing_directory_leaves_nothing_behind(tmp_path: Path) -> None:
    """When not even the temporary file can be created, the error propagates and nothing is left."""
    target = tmp_path / "missing" / "leads.csv"
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    with pytest.raises(FileNotFoundError):
        await write_export_to_path(
            exporter, target, _leads(), ExportFormat.CSV, ExportProfile.COMPACT, overwrite=False
        )
    assert _names(tmp_path) == []


def test_seal_never_changes_the_mode_through_a_swapped_in_symlink(tmp_path: Path) -> None:
    """The permissions are set on the open file, not on whatever the temporary name has become."""
    victim = tmp_path / "private.txt"
    victim.write_bytes(b"secret")
    victim.chmod(0o600)
    fh, temp = open_temp(tmp_path / "x.csv", hidden=False)
    moved = tmp_path / "moved"
    temp.rename(moved)
    temp.symlink_to(victim)
    previous = os.umask(0o022)
    try:
        seal(fh, temp)
    finally:
        os.umask(previous)
    assert stat.S_IMODE(victim.stat().st_mode) == 0o600
    assert stat.S_IMODE(moved.stat().st_mode) == 0o644


async def test_cancel_while_the_temporary_file_is_created_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancellation that arrives while the file is being created still removes it."""
    loop = asyncio.get_running_loop()
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    task: asyncio.Task[object]

    def cancelled_during_open(path: Path, *, hidden: bool) -> object:
        opened = open_temp(path, hidden=hidden)
        loop.call_soon_threadsafe(task.cancel)
        time.sleep(0.05)  # the cancellation arrives before the file is handed over
        return opened

    monkeypatch.setattr(files, "open_temp", cancelled_during_open)
    task = asyncio.create_task(
        write_export_to_path(
            exporter,
            tmp_path / "leads.csv",
            _leads(),
            ExportFormat.CSV,
            ExportProfile.COMPACT,
            overwrite=False,
        )
    )
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _names(tmp_path) == []
