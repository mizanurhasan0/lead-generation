"""The publish step: a finished temporary file becomes the final file, or does not (finding 7).

``publish`` never replaces an existing file without ``overwrite``: with a no-clobber hard link,
or with an exclusive claim where the filesystem has no hard links. So of two publishers exactly
one wins, and a file that appeared after the CLI's pre-flight check is kept. It never removes
the temporary file: the caller owns it; ``write_export_file`` removes it in every case.
"""

import errno
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from leadatlas.domain import ExportFormat, ExportProfile, LeadView
from leadatlas.export import ExportResult, LeadExporter
from leadatlas.export.files import discard, open_temp, publish, write_export_file
from tests.unit.export.fixture_leads import fixture_leads


def _names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def _temp_with(target: Path, data: bytes) -> Path:
    fh, temp = open_temp(target, hidden=True)
    fh.write(data)
    fh.close()
    return temp


async def _leads() -> AsyncIterator[LeadView]:
    for lead in fixture_leads():
        yield lead


async def _write(target: Path, *, final_for: Callable[[str], Path] | None = None) -> ExportResult:
    """One export of the fixture leads onto ``target``, never overwriting on its own."""
    exporter = LeadExporter(batch_rows=2, csv_excel_text=True)
    return await write_export_file(
        exporter,
        target,
        _leads(),
        ExportFormat.CSV,
        ExportProfile.COMPACT,
        overwrite=False,
        final_for=final_for,
    )


# ------------------------------------------------------------------ publish, the file operation


def test_publish_without_overwrite_never_clobbers(tmp_path: Path) -> None:
    target = tmp_path / "out.csv"
    target.write_bytes(b"theirs")
    temp = _temp_with(target, b"ours")
    assert publish(temp, target, overwrite=False) is False
    assert target.read_bytes() == b"theirs"
    assert temp.exists()  # kept: it belongs to the caller
    assert publish(temp, target, overwrite=True) is True  # and when it does,
    assert target.read_bytes() == b"ours"
    assert not temp.exists()  # the rename consumed the temporary file


@pytest.mark.usefixtures("no_hard_links")
def test_publish_without_hard_links_still_lets_only_one_win(tmp_path: Path) -> None:
    """On a filesystem without hard links: the name is claimed exclusively."""
    target = tmp_path / "out.csv"
    temps = [_temp_with(target, text) for text in (b"first", b"second")]
    results = [publish(temp, target, overwrite=False) for temp in temps]
    assert sorted(results) == [False, True]
    assert target.read_bytes() in {b"first", b"second"}
    assert target.stat().st_size == 5  # a complete file, never the empty claim
    loser = temps[results.index(False)]
    assert loser.exists()  # the loser's caller removes it
    discard(None, loser)
    assert _names(tmp_path) == ["out.csv"]


@pytest.mark.usefixtures("no_hard_links")
def test_publish_without_hard_links_never_trusts_a_stale_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There, too, the decision is the exclusive create itself: a file that appeared after any
    earlier look (here every ``exists`` says "no") is not replaced."""
    monkeypatch.setattr(Path, "exists", lambda _self, **_kw: False)
    target = tmp_path / "out.csv"
    target.write_bytes(b"theirs")
    assert publish(_temp_with(target, b"ours"), target, overwrite=False) is False
    assert target.read_bytes() == b"theirs"


@pytest.mark.usefixtures("no_hard_links", "failing_replace")
async def test_a_failed_rename_onto_the_claim_leaves_no_empty_file(tmp_path: Path) -> None:
    """When the rename onto the claimed name fails, the empty claim is removed, the error
    propagates and nothing is left that a reader could take for the export."""
    with pytest.raises(OSError, match="input/output error"):
        await _write(tmp_path / "out.csv")
    assert _names(tmp_path) == []


async def test_any_other_link_error_fails_the_export_and_removes_the_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only "no hard links here" falls back to the claim; any other link error is a failure."""

    def broken_link(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EIO, "input/output error")

    monkeypatch.setattr(os, "link", broken_link)
    with pytest.raises(OSError, match="input/output error"):
        await _write(tmp_path / "out.csv")
    assert _names(tmp_path) == []


# ------------------------------------------------- write_export_file, with the temporary file


async def test_a_free_name_is_published_and_no_temporary_file_stays(tmp_path: Path) -> None:
    target = tmp_path / "out.csv"
    result = await _write(target)
    assert result.published is True
    assert target.read_bytes().startswith(b"\xef\xbb\xbf")
    assert _names(tmp_path) == ["out.csv"]


async def test_a_taken_name_is_only_reported(tmp_path: Path) -> None:
    """Without ``overwrite`` a taken name means nothing is written."""
    target = tmp_path / "out.csv"
    target.write_bytes(b"theirs")
    result = await _write(target)
    assert result.published is False
    assert target.read_bytes() == b"theirs"
    assert _names(tmp_path) == ["out.csv"]


async def test_the_final_name_can_be_chosen_from_the_checksum(tmp_path: Path) -> None:
    """The export task names a file after its content: the name is asked for once the checksum
    is known, and the temporary file is still named after ``path``."""
    result = await _write(tmp_path / "out.csv", final_for=lambda sha: tmp_path / f"{sha}.csv")
    assert result.published is True
    assert _names(tmp_path) == [f"{result.sha256}.csv"]
